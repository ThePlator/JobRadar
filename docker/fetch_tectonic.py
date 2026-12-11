"""Download one Tectonic release into /usr/local/bin, checking its SHA-256 (Docker build only)."""

import hashlib
import io
import sys
import tarfile
import urllib.request

version, triple, want = sys.argv[1:4]
url = (
    "https://github.com/tectonic-typesetting/tectonic/releases/download/"
    f"tectonic%40{version}/tectonic-{version}-{triple}.tar.gz"
)
data = urllib.request.urlopen(url, timeout=120).read()  # noqa: S310 (fixed https URL)
if hashlib.sha256(data).hexdigest() != want:
    sys.exit("Tectonic download doesn't match its checksum")
with tarfile.open(fileobj=io.BytesIO(data)) as tar:
    tar.extract("tectonic", "/usr/local/bin", filter="data")
