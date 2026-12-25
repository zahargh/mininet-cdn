"""Object metadata and client-side delivery policy, independent of Mininet."""
import re
from dataclasses import asdict, dataclass

MODES = ("dns-based", "anycast", "mixed")
DEFAULT_THRESHOLD = 1024 * 1024

@dataclass(frozen=True)
class ObjectMetadata:
    path: str
    size_bytes: int
    content_type: str = "application/octet-stream"
    forced_method: str | None = None

    def __post_init__(self):
        if (not isinstance(self.path, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+", self.path)
                or any(part in ("", ".", "..") for part in self.path.split("/"))):
            raise ValueError("Object paths must be relative URL-safe paths without dot segments")
        if type(self.size_bytes) is not int or self.size_bytes < 0:
            raise ValueError("Object size_bytes must be a nonnegative integer")
        if not isinstance(self.content_type, str) or not re.fullmatch(
                r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+", self.content_type):
            raise ValueError("Object content_type must be a simple MIME type")
        if self.forced_method not in (None, "anycast", "dns-based"):
            raise ValueError("forced_method must be null, anycast or dns-based")

    def to_dict(self):
        return {key: value for key, value in asdict(self).items() if key != "path"}

@dataclass(frozen=True)
class DeliveryPolicy:
    mode: str = "mixed"
    dns_threshold_bytes: int = DEFAULT_THRESHOLD

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError("Delivery mode must be dns-based, anycast or mixed")
        if type(self.dns_threshold_bytes) is not int or self.dns_threshold_bytes < 1:
            raise ValueError("DNS threshold must be a positive integer number of bytes")

    def decision(self, metadata):
        if self.mode != "mixed":
            return self.mode, "pure-mode"
        if metadata.forced_method is not None:
            return metadata.forced_method, "object-override"
        return ("dns-based" if metadata.size_bytes >= self.dns_threshold_bytes
                else "anycast"), "size"

    def select(self, metadata):
        return self.decision(metadata)[0]

    def hostname(self, zone, metadata):
        prefix = "cdn" if self.select(metadata) == "dns-based" else "any"
        return prefix + "." + zone

def provider_objects(name, provider):
    objects = {"object.txt": ObjectMetadata("object.txt", len(name) + 1, "text/plain")}
    for path, metadata in provider.get("objects", {}).items():
        if path == "object.txt":
            raise ValueError("object.txt is reserved for the legacy delivery checks")
        objects[path] = ObjectMetadata(path=path, **metadata)
    return objects
