"""Generate and run the authoritative DNS, recursive DNS, origin and edge services."""
import ipaddress
import json
import re
import tempfile
from pathlib import Path
from delivery import DEFAULT_THRESHOLD, DeliveryPolicy, provider_objects


class CDNStack:
    def __init__(self, model, directory, port=8080, ecs=True, delivery_mode="mixed", dns_threshold_bytes=DEFAULT_THRESHOLD):
        self.model = model
        self.root = Path(directory).resolve()
        self.port = port
        self.ecs = ecs
        self.policy = DeliveryPolicy(delivery_mode, dns_threshold_bytes)
        spec = model.config["cdn"]
        self.ecs_bits = spec.get("ecs_bits", 24)
        if type(self.ecs_bits) is not int or not 1 <= self.ecs_bits <= 32:
            raise ValueError("ecs_bits must be an integer from 1 to 32")
        self.authority = spec["authority"]
        self.resolver = spec["resolver"]
        self.providers = spec["providers"]
        self.ttl = spec["ttl"]
        self.services = []
        self.edges = {}
        self.resolver_config = None
        self.objects = {name: provider_objects(name, provider)
                        for name, provider in self.providers.items()}
        self.catalog_path = self.root / "objects.json"
        if not self.providers or type(self.ttl) is not int or not 1 <= self.ttl <= 86400:
            raise ValueError("Configure providers and a TTL from 1 to 86400 seconds")
        placements = [self.authority, self.resolver]
        zones = set()
        for name, provider in self.providers.items():
            zone = provider["zone"]
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", name) or not re.fullmatch(r"(?:[a-z][a-z0-9-]{0,40}\.)+test", zone) or zone in zones:
                raise ValueError("Use unique local .test zones and simple provider names")
            zones.add(zone)
            placements.append(provider["origin"])
            sites = self.sites(name)
            if provider["default_site"] not in sites:
                raise ValueError("Default site must belong to its provider")
            for prefix, site in provider["mappings"].items():
                ipaddress.IPv4Network(prefix)
                if site not in sites:
                    raise ValueError("Mapping crosses provider boundary")
        if len(set(placements)) != len(placements) or any(n not in model.routers for n in placements):
            raise ValueError("Use distinct existing authority, resolver and origin nodes")

    def sites(self, name):
        return {node: router["unicast"].split("/")[0] for node, router in self.model.routers.items()
                if router.get("role") == "site" and router.get("provider") == name}

    def write(self, node, filename, content):
        directory = self.root / node
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / filename
        path.write_text(content, encoding="ascii")
        return path

    def zone(self, name, provider):
        sites = self.sites(name)
        auth_ip = self.model.router_ids[self.authority]
        records = [f'$TTL {self.ttl}', '@ IN SOA ns hostmaster (1 60 60 3600 8)',
                   '@ IN NS ns', f'ns IN A {auth_ip}',
                   f'any IN A {provider["anycast"].split("/")[0]}']
        if self.model.config["cdn"].get("trial_record"):
            records.append(f"trial IN A {sites[provider['default_site']]}")
        rules = sorted(provider["mappings"].items(),
                       key=lambda item: ipaddress.IPv4Network(item[0]).prefixlen, reverse=True)
        # Split the master-file record into quoted chunks; PowerDNS concatenates them.
        chunks = [';local p']
        for index, (prefix, site) in enumerate(rules):
            branch = 'if' if index == 0 else 'elseif'
            chunks.append(f" {branch} netmask({{'{prefix}'}}) then p='{sites[site]}'")
        default = sites[provider["default_site"]]
        chunks.append(f" else p='{default}' end " if rules else f" p='{default}' ")
        if self.model.config["cdn"].get("health_checks", True):
            chunks.extend(self.health_policy(sites, auth_ip))
        else:
            chunks.append("return p")
        records.append('cdn IN LUA A (\n' + '\n'.join(f' "{part}"' for part in chunks) + '\n)')
        return '\n'.join(records) + '\n'

    def health_policy(self, sites, auth_ip):
        # 4.5 accepts one flat pool. "all" also returns the full pool on
        # total failure. Include an unserved loopback in the authority namespace
        # to distinguish that fallback from a list of genuinely healthy edges.
        chunks = ["local up=ifportup(" + str(self.port) + ",{'127.0.0.2',"]
        chunks.extend(f"'{address}'," for address in sites.values())
        chunks.append("},{source='" + auth_ip + "',selector='all',backupSelector='all',timeout='1'}) ")
        chunks.append("local first=nil local preferred=false ")
        chunks.append("for _,ip in ipairs(up) do if ip=='127.0.0.2' then return {} end ")
        chunks.append("first=first or ip if ip==p then preferred=true end end ")
        chunks.append("if preferred then return p end return first or {}")
        return chunks

    def render_authority(self):
        node = self.authority
        zones = []
        for name, provider in self.providers.items():
            zone = provider["zone"]
            path = self.write(node, zone + ".zone", self.zone(name, provider))
            zones.append(f'zone "{zone}" {{ type master; file "{path}"; }};')
        named = self.write(node, "named.conf", "\n".join(zones) + "\n")
        directory = self.root / node
        self.write(node, "pdns.conf", f"""launch=bind
bind-config={named}
local-address={self.model.router_ids[node]}
enable-lua-records=yes
edns-subnet-processing=yes
cache-ttl=0
query-cache-ttl=0
negquery-cache-ttl=0
socket-dir={directory}
daemon=no
guardian=no
""")
        self.services.append((node, ["pdns_server", "--config-dir=" + str(directory)]))

    def render_resolver(self, working_directory=None):
        node = self.resolver
        address = self.model.router_ids[node]
        authority = self.model.router_ids[self.authority]
        modules = "subnetcache iterator" if self.ecs else "iterator"
        config = [f"""server:
  username: ""
  chroot: ""
  use-syslog: no
  do-ip6: no
  do-daemonize: no
  pidfile: ""
  directory: "{working_directory or self.root / node}"
  interface: {address}
  outgoing-interface: {address}
  access-control: 10.0.0.0/8 allow
  local-zone: "test." nodefault
  module-config: "{modules}"
""".rstrip()]
        for router in self.model.routers.values():
            if "client_ip" in router:
                config.append(f'  access-control: {router["client_ip"]}/32 allow')
        if self.ecs:
            config.extend([f"  send-client-subnet: {authority}", f"  max-client-subnet-ipv4: {self.ecs_bits}"])
        for provider in self.providers.values():
            config.extend(["stub-zone:", f'  name: "{provider["zone"]}"', f"  stub-addr: {authority}"])
        path = self.write(node, "unbound.conf", "\n".join(config) + "\n")
        self.services.append((node, ["unbound", "-d", "-c", str(path)]))

    def render_content(self, name, provider):
        origin = provider["origin"]
        origin_ip = self.model.router_ids[origin]
        directory = self.root / origin / "objects"
        directory.mkdir(parents=True, exist_ok=True)
        # Reuse a fixed block so even a 128 MiB file needs little memory.
        block = ((name + "\n").encode("ascii") * (65536 // (len(name) + 1) + 1))[:65536]
        for metadata in self.objects[name].values():
            path = directory / metadata.path
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as output:
                blocks, remainder = divmod(metadata.size_bytes, len(block))
                for _ in range(blocks):
                    output.write(block)
                output.write(block[:remainder])
            path.chmod(0o644)
        locations = "\n".join(
            f'        location = /{metadata.path} {{ default_type {metadata.content_type}; }}'
            for metadata in self.objects[name].values())
        origin_dir = directory.parent
        config = self.write(origin, "nginx.conf", f"""daemon off;
worker_processes 1;
pid "{origin_dir}/nginx.pid";
error_log stderr;
events {{ worker_connections 128; }}
http {{
    access_log "{origin_dir}/access.log";
    client_body_temp_path "{origin_dir}/body";
    server {{
        listen {origin_ip}:8081;
        root "{directory}";
        types {{ }}
        gzip off;
    {locations}
    }}
}}
""")
        self.services.append((origin, ["nginx", "-p", str(origin_dir) + "/", "-c", str(config)]))
        for site, address in self.sites(name).items():
            directory = self.root / site
            config = self.write(site, "nginx.conf", nginx_config(
                directory, name, site, address, origin_ip, self.port, provider.get("cache"),
                self.model.routers[site].get("cache")))
            self.services.append((site, ["nginx", "-p", str(directory) + "/", "-c", str(config)]))

    def render(self, resolver_directory=None):
        self.services.clear()
        for name, provider in self.providers.items():
            self.render_content(name, provider)
        self.render_authority()
        self.render_resolver(resolver_directory)
        catalog = dict(delivery_mode=self.policy.mode,
                       dns_threshold_bytes=self.policy.dns_threshold_bytes, port=self.port,
                       providers={name: dict(zone=spec["zone"], sites=self.sites(name),
                                  anycast=spec["anycast"].split("/")[0],
                                  objects={path: metadata.to_dict()
                                           for path, metadata in self.objects[name].items()})
                                  for name, spec in self.providers.items()})
        self.catalog_path.write_text(json.dumps(catalog, indent=2) + "\n", encoding="ascii")

    def start(self, lab, resolver_directory=Path("/etc/unbound")):
        self.render(resolver_directory)
        for node, command in self.services:
            if node == self.resolver and command[0] == "unbound":
                # Ubuntu confines the daemon to its packaged config tree. Keep
                # a unique live copy outside the host resolver's include glob.
                with tempfile.NamedTemporaryFile(dir=resolver_directory, prefix="mininet-cdn-",
                                                 suffix=".cfg", delete=False) as staged:
                    self.resolver_config = Path(staged.name)
                    staged.write(Path(command[-1]).read_bytes())
                command = [*command[:-1], str(self.resolver_config)]
            process = lab.start_process(node, command, 'service.log')
            if self.model.routers[node].get('role') == 'site':
                self.edges[node] = process

    def remove_runtime_config(self):
        if self.resolver_config is not None:
            self.resolver_config.unlink(missing_ok=True)
            self.resolver_config = None


def cache_policy(*layers):
    options = dict(enabled=True, ttl=60, size_mb=16)
    for layer in layers:
        if layer is None:
            continue
        if not isinstance(layer, dict) or layer.keys() - options.keys():
            raise ValueError("Invalid cache policy")
        options.update(layer)
    if type(options["enabled"]) is not bool:
        raise ValueError("Expected boolean cache.enabled")
    for key in ("ttl", "size_mb"):
        if type(options[key]) is not int or not 1 <= options[key] <= 86400:
            raise ValueError(f"Invalid cache.{key}")
    return options


def nginx_config(directory, provider, site, address, origin_ip, port, defaults=None, override=None):
    policy = cache_policy(defaults, override)
    zone, status = ("edge", "$upstream_cache_status") if policy["enabled"] else ("off", "DISABLED")
    return f"""daemon off;
worker_processes 1;
pid "{directory}/nginx.pid";
error_log stderr;
events {{ worker_connections 128; }}
http {{
    access_log "{directory}/access.log";
    client_body_temp_path "{directory}/body";
    proxy_temp_path "{directory}/proxy";
    proxy_cache_path "{directory}/cache" keys_zone=edge:1m max_size={policy["size_mb"]}m;
    server {{
        listen {port};
        location / {{
            proxy_bind {address};
            proxy_pass http://{origin_ip}:8081;
            proxy_cache {zone};
            proxy_cache_key "$proxy_host$request_uri";
            proxy_cache_revalidate on;
            proxy_cache_lock on;
            proxy_cache_valid 200 {policy["ttl"]}s;
            add_header X-CDN-Provider {provider} always;
            add_header X-CDN-Site {site} always;
            add_header X-Cache {status} always;
        }}
    }}
}}
"""
