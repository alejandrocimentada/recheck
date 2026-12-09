"""Step 0b: fetch the public data and code the paper itself cites (competition rule 5(a)(ii)).

- Finds accession numbers, data DOIs and data/code URLs in the paper text (and, only if enabled, the README).
- Downloads ONLY from an allowlist of data/code repository domains, so it can never retrieve reviews, commentaries,
  corrections or retraction notices from outside the folder (rule 5b). Every redirect hop is checked too; only a
  download that starts at a repository's file endpoint may follow redirects to any HTTPS storage host, and then
  only a file (never a web page) within the size limits is kept.
- Size cap per file and in total, a timeout per request. Files go into a working copy OUTSIDE the paper folder;
  the paper folder is never written to.
- Controlled-access or login-only resources are recorded as "cited but not publicly accessible".
Nothing here knows about specific papers: patterns are generic repository identifiers.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import shutil
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import config

FETCH_SUBDIR = "_recheck_fetched"
USER_AGENT = "recheck-auditor/0.1 (research reproducibility tool)"

# Hosts a download may START from: public data and code repositories only. No journal, preprint-comment,
# review or news sites: nothing that publishes assessments of papers (rule 5b).
ALLOWED_HOSTS = (
    # general-purpose repositories
    "zenodo.org", "figshare.com", "api.figshare.com", "ndownloader.figshare.com", "datadryad.org", "osf.io",
    "api.osf.io", "files.osf.io", "dataverse.harvard.edu", "data.mendeley.com", "data.4tu.nl", "openneuro.org",
    "s3.amazonaws.com",
    # code
    "github.com", "api.github.com", "codeload.github.com", "raw.githubusercontent.com", "gitlab.com",
    # life sciences (NCBI, EBI/ENA)
    "ftp.ncbi.nlm.nih.gov", "ftp.ebi.ac.uk",
    # ecology and earth sciences (EDI / LTER, PANGAEA)
    "portal.edirepository.org", "portal.lternet.edu", "pasta.lternet.edu", "pasta.edirepository.org",
    "doi.pangaea.de", "store.pangaea.de", "download.pangaea.de",
)
# Paths allowed on hosts that also serve other content: only the data-archive paths.
ALLOWED_PATHS = {
    "www.ncbi.nlm.nih.gov": ("/geo/",),
    "www.ebi.ac.uk": ("/biostudies/api/", "/biostudies/files/", "/arrayexpress/files/", "/ena/browser/api/"),
    "huggingface.co": ("/datasets/",),
}
# Publishers: a journal site also hosts comments, corrections and retraction notices (rule 5b), so from these hosts
# only a direct supplementary FILE may be downloaded, never an article page. A data file (csv, tsv, xlsx, zip, txt...)
# qualifies by its extension; a PDF, or a link without an extension, only when the URL marks it as supplementary
# material. A web page returned instead of a file is refused at download time.
PUBLISHER_HOST_SUFFIXES = (
    "plos.org", "springer.com", "springernature.com", "nature.com", "biomedcentral.com", "els-cdn.com",
    "elsevier.com", "sciencedirect.com", "cell.com", "thelancet.com", "wiley.com", "oup.com", "silverchair-cdn.com",
    "frontiersin.org", "elifesciences.org", "biorxiv.org", "medrxiv.org", "pnas.org", "science.org", "mdpi.com",
    "mdpi-res.com", "sagepub.com", "tandfonline.com", "bmj.com", "peerj.com", "royalsocietypublishing.org",
    "pubs.acs.org", "cambridge.org", "jamanetwork.com", "nejm.org", "europepmc.org", "ncbi.nlm.nih.gov",
    "copernicus.org", "aip.org", "iop.org", "ieee.org", "acm.org", "physiology.org", "asm.org", "jneurosci.org",
)
SUPP_DATA_EXT = re.compile(r"\.(csv|tsv|txt|tab|xlsx?|xlsm|zip|gz|tgz|tar|dat|json|sav|dta|rds|rdata|sas7bdat|xpt)$", re.I)
SUPP_MARKER = re.compile(r"suppl|supporting|/doi/suppl/|downloadsupplement|moesm|mmc\d|media-\d|/bin/|esm\d|"
                         r"type=supplementary|/attachments?/|appendix|\bs\d{1,2}[_\-.]", re.I)
# Hosts allowed only as the TARGET of a redirect from an allowlisted repository (its file storage).
STORAGE_HOST_SUFFIXES = (".amazonaws.com", "storage.googleapis.com", ".osf.io", ".figshare.com", ".zenodo.org",
                         ".githubusercontent.com", ".blob.core.windows.net")

# ---------------------------------------------------------------- finding what the paper cites

# A URL broken over a line end in PDF text ("https://portal.\nlternet.edu/", "http://\nexample.org/x") is rejoined
# first, but only when the next fragment looks like more URL (contains '.', '/', '-', '_' or a digit): a footer like
# "http://journal.org/\nDownloaded on ..." stays apart.
_BROKEN_URL = re.compile(r"((?:https?://|www\.)(?:\S*?[./\-_=?&:])?)[ \t]*\n[ \t]*(?=[\w/]\S*[./\-_\d])", re.I)
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.I)

PATTERNS = [
    # (kind, regex, group giving the id)
    ("geo", re.compile(r"\b(GSE\d{3,})\b"), 1),
    ("arrayexpress", re.compile(r"\b(E-[A-Z]{4}-\d+)\b"), 1),
    ("sra", re.compile(r"\b((?:SRP|SRR|SRX|SRS|ERP|ERR|DRP|DRR|PRJNA|PRJEB|PRJDB)\d{4,})\b"), 1),
    ("dbgap", re.compile(r"\b(phs\d{6}(?:\.v\d+\.p\d+)?)\b"), 1),
    ("ega", re.compile(r"\b(EGA[SD]\d{11})\b"), 1),
    ("synapse", re.compile(r"\b(syn\d{6,})\b"), 1),
    ("zenodo", re.compile(r"(?:10\.5281/zenodo\.|zenodo\.org/records?/)(\d+)", re.I), 1),
    ("figshare", re.compile(r"(?:10\.6084/m9\.figshare\.|figshare\.com/articles/(?:[\w\-]+/)*)(\d{5,})", re.I), 1),
    ("dryad", re.compile(r"10\.5061/(dryad\.[a-z0-9]+)", re.I), 1),
    ("osf", re.compile(r"(?:osf\.io/|10\.17605/OSF\.IO/)([a-z0-9]{5})\b", re.I), 1),
    ("github", re.compile(r"github\.com/([\w.\-]+/[\w.\-]+)", re.I), 1),
    ("dataverse", re.compile(r"\b(?:doi:\s*|doi\.org/)?10\.7910/DVN/([A-Z0-9]{6})\b", re.I), 1),
    ("pangaea", re.compile(r"10\.1594/PANGAEA\.(\d+)", re.I), 1),
    ("edi", re.compile(r"\b((?:knb-lter-[a-z]{3}|edi)\.\d+)(?:\.\d+)?\b", re.I), 1),
    ("biostudies", re.compile(r"\b(S-[A-Z]{4}\d+)\b"), 1),
    ("mendeley", re.compile(r"10\.17632/([a-z0-9]{10})(?:\.\d+)?", re.I), 1),
    ("codeocean", re.compile(r"(10\.24433/CO\.[\w.]+?|codeocean\.com/capsule/\d+)(?=[\s,;)\]]|\.\s|\.?$)", re.I), 1),
    ("icpsr", re.compile(r"\b(10\.3886/(?:ICPSR|E)\d+(?:\.v\d+)?)\b", re.I), 1),
    ("ukds", re.compile(r"\b(10\.5255/UKDA-SN-\d+(?:-\d+)?)\b", re.I), 1),
]
# LTER sites number their datasets; the Environmental Data Initiative archives each one as package
# knb-lter-<site>.<number>. "PAL-LTER ... datasets #219, 220, and 221" therefore names three EDI packages.
_LTER_SITE_DATASETS = re.compile(r"\b([A-Z]{3})[- ]LTER\b[^.]{0,160}?\bdata ?sets?\s*(?:#|nos?\.?|numbers?)\s*"
                                 r"(\d{1,5}(?:\s*(?:,|and|&)\s*(?:and\s+)?#?\d{1,5})*)", re.I)
# Login-only or controlled access by design: never downloaded, recorded as such.
CONTROLLED = {
    "dbgap": "controlled access (dbGaP authorization required)",
    "ega": "controlled access (EGA data access committee)",
    "synapse": "login required (Synapse account and data-use terms)",
    "codeocean": "login required (downloading a Code Ocean capsule needs an account)",
    "icpsr": "login required (ICPSR / openICPSR account and data-use terms)",
    "ukds": "login required (UK Data Service registration)",
}
NO_API = {"mendeley": "Mendeley Data has no documented public file API; cited dataset recorded, not downloaded"}
SRA_NOTE = "raw sequencing reads: exceed this system's download size limits; not downloaded"

FILE_EXT = re.compile(r"\.(csv|tsv|txt|tab|dat|xlsx?|xlsm|json|rds|rda|rdata|parquet|feather|sav|dta|sas7bdat|xpt|"
                      r"h5|hdf5|mat|xml|zip|gz|tgz|tar|py|r|ipynb|rmd|m|jl|do|pdf)$", re.I)


def _unbreak(text: str) -> str:
    prev = None
    while prev != text:
        prev, text = text, _BROKEN_URL.sub(r"\1", text)
    return text


def _clean_id(kind: str, ident: str) -> str:
    ident = ident.rstrip(".,;:")
    if kind == "github":
        parts = ident.split("/")
        ident = "/".join(parts[:2])
        ident = re.sub(r"\.git$", "", ident)
    return ident


def find_cited_resources(ing: dict) -> list[dict]:
    """Resources cited in the main paper and supplements (always) and the README (only with FETCH_FROM_README).
    One entry per (kind, id), with the first page and the exact passage that cites it."""
    sources = []
    for d in ing.get("docs", []):
        for pg in d.get("pages", []):
            sources.append(("paper" if d["role"] == "paper" else "supplement", d["doc"], pg["page"], pg.get("text") or ""))
    if ing.get("readme_text"):
        sources.append(("readme", "README", None, ing["readme_text"]))
    found: dict[tuple, dict] = {}
    for where, doc, page, raw in sources:
        text = _unbreak(raw)
        hits = []
        for kind, rx, g in PATTERNS:
            for m in rx.finditer(text):
                hits.append((kind, _clean_id(kind, m.group(g)), m.start(), m.end()))
        for m in _LTER_SITE_DATASETS.finditer(text):
            for n in re.findall(r"\d+", m.group(2)):
                hits.append(("edi", f"knb-lter-{m.group(1).lower()}.{n}", m.start(), m.end()))
        for m in _URL.finditer(text):
            url = m.group(0).rstrip(".,;:")
            if not url.lower().startswith("http"):
                url = "https://" + url
            if (FILE_EXT.search(urllib.parse.urlsplit(url).path) or is_publisher_supplement(url)) and host_allowed(url):
                hits.append(("url", url, m.start(), m.end()))     # a direct file on a repository host
            else:
                hits.append(("link", url, m.start(), m.end()))    # kept below only if it names a data location
        for kind, ident, a, b in hits:
            key = (kind, ident.lower())
            ctx = " ".join(text[max(0, a - 120):b + 60].split())
            if key in found:
                if where != "readme" and found[key]["cited_in"] == "readme":
                    found[key].update(cited_in=where, doc=doc, page=page, quote=ctx)
                continue
            found[key] = {"kind": kind, "id": ident, "cited_in": where, "doc": doc, "page": page, "quote": ctx,
                          "_lead": text[max(0, a - 60):a]}
    # A plain link is kept only when no repository pattern already covers the same text.
    covered = {r["id"].lower() for r in found.values() if r["kind"] not in ("link", "url")}
    out = []
    for r in found.values():
        lead = r.pop("_lead", "")
        host = (urllib.parse.urlsplit(r["id"]).hostname or "").lower()
        if r["kind"] == "link" and (host in ("doi.org", "dx.doi.org")      # article DOIs; data DOIs match patterns
                                    or any(c in r["id"].lower() for c in covered) or not _is_data_link(r["id"], lead)):
            continue
        out.append(r)
    return out


DATA_WORDS = re.compile(r"\bdata\b|dataset|data ?portal|repositor|archived?\b|deposited|accession|\bcode\b", re.I)


def _is_data_link(url: str, lead: str = "") -> bool:
    """A link worth recording: on a data/code host, or named as a data location by its URL or by the words just
    before it in the paper ("... Data Portal: https://...")."""
    return host_allowed(url) or bool(DATA_WORDS.search(url) or DATA_WORDS.search(lead))


# ---------------------------------------------------------------- allowlist and HTTP

def _publisher_host(host: str) -> bool:
    return any(host == h or host.endswith("." + h) for h in PUBLISHER_HOST_SUFFIXES)


def is_publisher_supplement(url: str) -> bool:
    """A direct supplementary file on a publisher host: a data-file extension, or a supplementary-material marker in
    the URL (required for PDFs and extensionless links). Article pages, PDFs of articles and notices never qualify."""
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("https", "http") or not _publisher_host((p.hostname or "").lower()):
        return False
    path = urllib.parse.unquote(p.path)
    if SUPP_DATA_EXT.search(path):
        return True
    return bool(SUPP_MARKER.search(path + "?" + p.query))


def host_allowed(url: str, redirect: bool = False) -> bool:
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("https", "http"):
        return False
    host = (p.hostname or "").lower()
    if host in ALLOWED_HOSTS or any(host.endswith("." + h) for h in ("figshare.com", "zenodo.org", "osf.io")):
        return True
    for h, paths in ALLOWED_PATHS.items():
        if host == h and any(p.path.startswith(x) for x in paths):
            return True
    if is_publisher_supplement(url):
        return True
    # a publisher's supplementary link may redirect to its file CDN; the download still refuses a web page
    if redirect and _publisher_host(host):
        return True
    return redirect and any(host.endswith(s) or host == s.lstrip(".") for s in STORAGE_HOST_SUFFIXES)


class NotAllowed(Exception):
    pass


# A repository's FILE download endpoint (not a landing or article page). OSF, figshare, Zenodo, Dryad, Dataverse and
# GitHub answer these with a redirect to whatever cloud storage holds the bytes (S3, Google Cloud, Azure, Oracle
# Cloud...), and the storage host changes without notice. A download that STARTS here may follow redirects to any
# HTTPS host; the response is kept only if it is a file within the size limits, never a web page (see _download).
REPO_FILE_ENDPOINTS = (
    ("osf.io", re.compile(r"^/download/[\w-]+/?$|^/[a-z0-9]{5}/download/?$", re.I)),
    ("files.osf.io", re.compile(r"^/v1/resources/[a-z0-9]{5}/providers/[\w-]+/.+", re.I)),
    ("ndownloader.figshare.com", re.compile(r"^/files/\d+/?$")),
    ("figshare.com", re.compile(r"^/ndownloader/files/\d+/?$")),
    ("zenodo.org", re.compile(r"^/(?:api/)?records/\d+/files/.+|^/api/files/[\w-]+/.+")),
    ("datadryad.org", re.compile(r"^/api/v2/files/\d+/download/?$")),
    ("dataverse.harvard.edu", re.compile(r"^/api/access/datafile/\d+")),
    ("codeload.github.com", re.compile(r"^/[\w.-]+/[\w.-]+/(?:zip|tar\.gz|legacy\.zip)/")),
    ("github.com", re.compile(r"^/[\w.-]+/[\w.-]+/(?:releases/download|archive|raw)/")),
)


def is_repository_file_endpoint(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == h and rx.search(p.path) for h, rx in REPO_FILE_ENDPOINTS)


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """Every redirect hop is checked. From a repository file endpoint (open_file_redirects) any HTTPS host is
    followed; otherwise only allowlisted hosts and known storage hosts."""
    def __init__(self, open_file_redirects: bool = False):
        self.open_file_redirects = open_file_redirects

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req is not None:
            newurl = urllib.parse.urljoin(req.full_url, newurl)
        if self.open_file_redirects:
            if urllib.parse.urlsplit(newurl).scheme != "https":
                raise NotAllowed(f"a repository file download redirected to a non-HTTPS address: {newurl[:80]}")
        elif not host_allowed(newurl, redirect=True):
            raise NotAllowed(f"redirect to a host outside the allowlist: {urllib.parse.urlsplit(newurl).hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


TRANSPORT_HANDLERS: tuple = ()   # extra urllib handlers; tests put a fake HTTPS transport here (no network)


def http_open(url: str, timeout: float, file_download: bool = False):
    """Open a URL on the allowlist. file_download: the request fetches a file (not metadata), so redirects from a
    repository file endpoint may go to any HTTPS storage host. Replaced by a fake in some tests."""
    if not host_allowed(url):
        raise NotAllowed(f"host not on the data/code repository allowlist: {urllib.parse.urlsplit(url).hostname}")
    redirects = _CheckedRedirect(open_file_redirects=file_download and is_repository_file_endpoint(url))
    opener = urllib.request.build_opener(redirects, *TRANSPORT_HANDLERS)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    return opener.open(req, timeout=timeout)


def _get_json(url: str):
    with http_open(url, config.FETCH_TIMEOUT_S) as r:
        return json.loads(r.read(5 * 2**20).decode("utf-8", "replace"))


def _get_text(url: str) -> str:
    with http_open(url, config.FETCH_TIMEOUT_S) as r:
        return r.read(5 * 2**20).decode("utf-8", "replace")


def _listing(url: str) -> list[dict]:
    """Files in an HTML directory listing (GEO / EBI FTP over HTTPS)."""
    html = _get_text(url)
    names = re.findall(r'href="([^"?/][^"?]*[^/])"', html)
    return [{"name": n.split("/")[-1], "url": urllib.parse.urljoin(url, n), "size": None}
            for n in dict.fromkeys(names) if FILE_EXT.search(n)]


# ---------------------------------------------------------------- resolving a resource to files

def resolve(r: dict) -> tuple[list[dict], str | None]:
    """(files, note). files: [{name, url, size}]. note explains why nothing can be downloaded."""
    kind, ident = r["kind"], r["id"]
    if kind in CONTROLLED:
        return [], CONTROLLED[kind]
    if kind in NO_API:
        return [], NO_API[kind]
    if kind == "sra":
        return [], SRA_NOTE
    if kind == "zenodo":
        d = _get_json(f"https://zenodo.org/api/records/{ident}")
        return [{"name": f["key"], "url": f["links"]["self"], "size": f.get("size")} for f in d.get("files", [])], None
    if kind == "figshare":
        d = _get_json(f"https://api.figshare.com/v2/articles/{ident}")
        return [{"name": f["name"], "url": f["download_url"], "size": f.get("size")} for f in d.get("files", [])], None
    if kind == "dryad":
        doi = urllib.parse.quote(f"doi:10.5061/{ident}", safe="")
        d = _get_json(f"https://datadryad.org/api/v2/datasets/{doi}")
        ver = d["_links"]["stash:version"]["href"]
        fl = _get_json(urllib.parse.urljoin("https://datadryad.org", ver + "/files"))
        return [{"name": f["path"], "url": urllib.parse.urljoin("https://datadryad.org", f["_links"]["stash:download"]["href"]),
                 "size": f.get("size")} for f in fl.get("_embedded", {}).get("stash:files", [])], None
    if kind == "osf":
        d = _get_json(f"https://api.osf.io/v2/nodes/{ident.lower()}/files/osfstorage/")
        return [{"name": x["attributes"]["name"], "url": x["links"]["download"], "size": x["attributes"].get("size")}
                for x in d.get("data", []) if x["attributes"].get("kind") == "file"], None
    if kind == "github":
        d = _get_json(f"https://api.github.com/repos/{ident}")
        if d.get("private"):
            return [], "repository is private"
        br = d.get("default_branch", "main")
        return [{"name": f"{ident.replace('/', '_')}.zip", "url": f"https://codeload.github.com/{ident}/zip/refs/heads/{br}",
                 "size": (d.get("size") or 0) * 1024 or None}], None
    if kind == "geo":
        stub = ident[:-3] + "nnn" if len(ident) > 6 else "GSEnnn"
        base = f"https://ftp.ncbi.nlm.nih.gov/geo/series/{stub}/{ident}/"
        files = []
        for sub in ("suppl/", "matrix/"):
            try:
                files += _listing(base + sub)
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
        return files, None if files else "no supplementary or series-matrix files listed"
    if kind == "dataverse":
        base = "https://dataverse.harvard.edu"
        d = _get_json(f"{base}/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/{ident.upper()}")
        files, restricted = [], []
        for f in d.get("data", {}).get("latestVersion", {}).get("files", []):
            df = f.get("dataFile", {})
            name = df.get("originalFileName") or f.get("label") or str(df.get("id"))
            if f.get("restricted"):
                restricted.append(name)
                continue
            files.append({"name": name, "url": f"{base}/api/access/datafile/{df['id']}?format=original",
                          "size": df.get("originalFileSize") or df.get("filesize")})
        note = (f"{len(restricted)} restricted file(s) need an access request: " + ", ".join(restricted[:5])) if restricted else None
        return files, note
    if kind == "pangaea":
        return [{"name": f"PANGAEA_{ident}.tab", "url": f"https://doi.pangaea.de/10.1594/PANGAEA.{ident}?format=textfile",
                 "size": None}], None
    if kind == "edi":
        scope, num = ident.lower().rsplit(".", 1)
        base = "https://pasta.lternet.edu/package"
        revs = [int(x) for x in _get_text(f"{base}/eml/{scope}/{num}").split() if x.isdigit()]
        if not revs:
            return [], "no published revision listed"
        rev = max(revs)
        files = []
        for line in _get_text(f"{base}/name/eml/{scope}/{num}/{rev}").splitlines():
            eid, _, ename = line.partition(",")
            if eid.strip():
                files.append({"name": ename.strip() or eid.strip(), "url": f"{base}/data/eml/{scope}/{num}/{rev}/{eid.strip()}",
                              "size": None, "revision": rev})
        return files, None if files else "package lists no data entities"
    if kind in ("arrayexpress", "biostudies"):
        info = _get_json(f"https://www.ebi.ac.uk/biostudies/api/v1/studies/{ident}/info")
        ftp = info.get("ftpLink") or info.get("httpLink") or ""
        url = re.sub(r"^ftp://", "https://", ftp).rstrip("/") + "/Files/"
        return _listing(url), None
    if kind == "url":
        return [{"name": Path(urllib.parse.urlsplit(ident).path).name, "url": ident, "size": None}], None
    if kind == "link":
        if not host_allowed(ident):
            return [], "cited location is not on the data/code repository allowlist; not downloaded"
        return [], "cited page is not a direct data file and no repository API is known for it; not downloaded"
    return [], "unknown resource type"


# ---------------------------------------------------------------- downloading

class TooBig(Exception):
    pass


_CTYPE_EXT = {"text/csv": ".csv", "text/tab-separated-values": ".tsv", "text/plain": ".txt", "application/zip": ".zip",
              "application/pdf": ".pdf", "application/json": ".json",
              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
              "application/vnd.ms-excel": ".xls"}


def _named(dest: Path, headers) -> Path:
    """A file whose cited name has no recognised extension takes it from the server (Content-Disposition filename,
    else Content-Type), so later steps can read it."""
    if FILE_EXT.search(dest.name):
        return dest
    cd = headers.get("Content-Disposition") or ""
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', cd, re.I)
    ext = Path(urllib.parse.unquote(m.group(1))).suffix if m else ""
    ext = ext or _CTYPE_EXT.get((headers.get("Content-Type") or "").split(";")[0].strip().lower(), "")
    return dest.with_name(dest.name + ext) if ext else dest


_HTML_START = re.compile(rb"^\s*(?:<!doctype\s+html|<html|<head|<body)", re.I)


def _download(url: str, dest: Path, cap: int) -> tuple[int, Path]:
    with http_open(url, config.FETCH_TIMEOUT_S, file_download=True) as r:
        final = getattr(r, "geturl", lambda: url)() or url
        # the bytes came from a host off the allowlist (a repository's cloud storage): only a file is accepted
        off_list = not host_allowed(final, redirect=True)
        ctype = (r.headers.get("Content-Type") or "").lower()
        n = int(r.headers.get("Content-Length") or 0)
        if n > cap:
            raise TooBig(f"{n / 2**20:.1f} MB over the per-file limit")
        if "text/html" in ctype and (off_list or dest.suffix.lower() not in (".html", ".htm")):
            raise PermissionError("the link returned a web page (often a login or terms page), not the file")
        dest = _named(dest, r.headers)
        dest.parent.mkdir(parents=True, exist_ok=True)
        got = 0
        with open(dest, "wb") as f:
            while chunk := r.read(1 << 16):
                if got == 0 and off_list and _HTML_START.match(chunk[:512]):
                    f.close()
                    dest.unlink(missing_ok=True)
                    raise PermissionError("the storage host returned a web page, not the file")
                got += len(chunk)
                if got > cap:
                    f.close()
                    dest.unlink(missing_ok=True)
                    raise TooBig(f"over the per-file limit of {cap / 2**20:.0f} MB")
                f.write(chunk)
    return got, dest


def _inside(base: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


MAX_PATH_CHARS = 240   # Windows' classic path limit is 260


def _too_long(p: Path) -> bool:
    return len(str(p.resolve())) > MAX_PATH_CHARS


def unpack(path: Path, cap: int, skipped: list | None = None) -> list[Path]:
    """Expand .zip / .tar(.gz) / .gz safely (no path escape, total size cap). Returns the resulting files; members
    whose path would be too long for the OS are added to `skipped`."""
    skipped = skipped if skipped is not None else []
    name = path.name.lower()
    out_dir = path.parent / ("x_" + path.name.split(".")[0][:16])
    if name.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            total = sum(i.file_size for i in z.infolist())
            if total > cap:
                raise TooBig(f"archive expands to {total / 2**20:.0f} MB, over the limit")
            for i in z.infolist():
                target = out_dir / i.filename
                if i.is_dir() or not _inside(out_dir, target):
                    continue
                if _too_long(target):
                    skipped.append(i.filename)
                    continue
                z.extract(i, out_dir)
    elif name.endswith((".tar", ".tar.gz", ".tgz")):
        with tarfile.open(path) as t:
            members = [m for m in t.getmembers() if m.isfile()]
            if sum(m.size for m in members) > cap:
                raise TooBig("archive expands over the limit")
            ok = [m for m in members if _inside(out_dir, out_dir / m.name)]
            skipped += [m.name for m in ok if _too_long(out_dir / m.name)]
            t.extractall(out_dir, members=[m for m in ok if m.name not in skipped], filter="data")
    elif name.endswith(".gz"):
        target = path.with_suffix("")
        with gzip.open(path, "rb") as src, open(target, "wb") as dst:
            got = 0
            while chunk := src.read(1 << 16):
                got += len(chunk)
                if got > cap:
                    dst.close()
                    target.unlink(missing_ok=True)
                    raise TooBig("decompressed file over the limit")
                dst.write(chunk)
        path.unlink()
        return [target]
    else:
        return [path]
    path.unlink()
    return [p for p in out_dir.rglob("*") if p.is_file()]


def _slug(r: dict) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{r['kind']}_{r['id']}")[:40]
    return s if r["kind"] not in ("url", "link") else f"{r['kind']}_{hashlib.sha1(r['id'].encode()).hexdigest()[:10]}"


def fetch_resources(resources: list[dict], dest_root: Path) -> list[dict]:
    """Download what can be downloaded. Each resource gets a status and the files it produced
    (relative to dest_root, with the source URL). Never raises."""
    total_cap = int(config.FETCH_MAX_TOTAL_MB * 2**20)
    file_cap = int(config.FETCH_MAX_FILE_MB * 2**20)
    used = 0
    for r in resources:
        r["files"] = []
        if r["cited_in"] == "readme" and not config.FETCH_FROM_README:
            r["status"] = "cited only in the README, not in the paper: not used (only resources the paper cites)"
            continue
        try:
            files, note = resolve(r)
        except NotAllowed as e:
            r["status"] = f"not downloaded: {e}"
            continue
        except urllib.error.HTTPError as e:
            r["status"] = ("cited but not publicly accessible: the repository refused automated public access (HTTP %d)"
                           % e.code if e.code in (401, 403)
                           else f"could not be resolved (HTTP {e.code})")
            continue
        except Exception as e:  # noqa: BLE001
            r["status"] = f"could not be resolved ({type(e).__name__}: {str(e)[:120]})"
            continue
        if note and not files:
            r["status"] = ("cited but not publicly accessible: " + note) if r["kind"] in CONTROLLED else note
            continue
        notes = [note] if note else []
        for f in files[: config.FETCH_MAX_FILES]:
            if f.get("size") and f["size"] > file_cap:
                notes.append(f"{f['name']}: {f['size'] / 2**20:.0f} MB, over the per-file limit")
                continue
            if used >= total_cap:
                notes.append(f"{f['name']}: total download limit reached")
                continue
            dest = dest_root / FETCH_SUBDIR / _slug(r) / re.sub(r"[^\w.\-]+", "_", Path(f["name"]).name)
            try:
                got, dest = _download(f["url"], dest, min(file_cap, total_cap - used))
                used += got
                if f.get("revision"):
                    r["revision"] = f["revision"]
                skipped: list = []
                for p in unpack(dest, file_cap, skipped):
                    r["files"].append({"path": p.relative_to(dest_root).as_posix(), "source_url": f["url"]})
                if skipped:
                    notes.append(f"{f['name']}: {len(skipped)} archive files skipped (path too long for this system)")
            except urllib.error.HTTPError as e:
                notes.append(f"{f['name']}: " + (
                    "not publicly accessible (the repository requires login or an API token to download; HTTP 401)"
                    if e.code == 401 else "not publicly accessible (access refused; HTTP 403)" if e.code == 403
                    else f"HTTP {e.code}"))
            except (TooBig, PermissionError, NotAllowed) as e:
                notes.append(f"{f['name']}: {e}")
            except Exception as e:  # noqa: BLE001
                notes.append(f"{f['name']}: {type(e).__name__}: {str(e)[:100]}")
        if len(files) > config.FETCH_MAX_FILES:
            notes.append(f"{len(files) - config.FETCH_MAX_FILES} more files not downloaded (file-count limit)")
        if r["files"]:
            r["status"] = "downloaded"
        elif notes and all("not publicly accessible" in n or "web page" in n for n in notes):
            r["status"] = ("cited but not publicly accessible: the repository lists the files but requires login or "
                           "an API token to download them" if any("HTTP 401" in n for n in notes)
                           else "cited but not publicly accessible")
        else:
            r["status"] = "nothing downloaded"
        r["notes"] = notes
    return resources


# ---------------------------------------------------------------- pipeline step

def fetch_cited(S: dict) -> None:
    """Find cited resources, download them into a working copy outside the paper folder, and add the files to the
    inventory with their source URL, profiled like any folder file. The paper folder itself is never written to."""
    from .ingest import classify, is_excluded_doc, profile_data_file, read_pdf_pages, sha256
    ing = S["ing"]
    resources = find_cited_resources(ing)
    S["fetch"] = {"enabled": config.FETCH, "resources": resources}
    if not config.FETCH or not resources:
        return
    source = Path(ing["folder"])
    work = Path(config.FETCH_DIR).resolve() / S["paper_id"]
    if work.exists():
        shutil.rmtree(work)
    if _inside(source, work):
        raise RuntimeError("fetch working copy must be outside the paper folder")
    work.mkdir(parents=True)
    fetch_resources(resources, work)
    new = [(f, r) for r in resources for f in r["files"]]
    if not new:
        shutil.rmtree(work, ignore_errors=True)
        return
    # working copy = the folder's files + the fetched ones; later steps read and run from it
    shutil.copytree(source, work, dirs_exist_ok=True)
    ing["source_folder"], ing["folder"] = str(source), str(work)
    for f, r in new:
        p = work / f["path"]
        kind = classify(p)
        entry = {"path": f["path"], "kind": kind, "size_bytes": p.stat().st_size, "sha256": sha256(p),
                 "fetched": True, "source_url": f["source_url"], "resource": f"{r['kind']} {r['id']}"}
        if p.suffix.lower() == ".pdf":
            reason = is_excluded_doc(f["path"], p)
            if reason:
                entry["excluded"] = reason
                ing["excluded"].append({"path": f["path"], "reason": reason})
            else:
                try:
                    ing["docs"].append({"doc": f["path"], "role": "supplement", "pages": read_pdf_pages(p),
                                        "source_url": f["source_url"]})
                except Exception as e:  # noqa: BLE001
                    entry["error"] = f"{type(e).__name__}: {e}"
        if kind == "data":
            entry["profile"] = profile_data_file(p)
        ing["inventory"].append(entry)


def source_unchanged(ing: dict) -> bool:
    """The original paper folder is byte-identical to what was ingested (fetched files excluded)."""
    from .ingest import sha256
    src = Path(ing.get("source_folder") or ing["folder"])
    for e in ing.get("inventory", []):
        if e.get("fetched"):
            continue
        p = src / e["path"]
        if not p.exists() or sha256(p) != e["sha256"]:
            return False
    return True
