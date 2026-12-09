"""Fetch step (rule 5(a)(ii)): synthetic papers from several fields, downloads mocked. No network."""
import email.message
import io
import json
import sys
import urllib.error
import urllib.request
import urllib.response
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor import config, fetch  # noqa: E402
from auditor.ingest import sha256  # noqa: E402


# ---------------------------------------------------------------- fakes

class FakeResp:
    def __init__(self, body: bytes, ctype="application/octet-stream", length=True):
        self._b = io.BytesIO(body)
        self.headers = {"Content-Type": ctype, **({"Content-Length": str(len(body))} if length else {})}

    def read(self, n=-1):
        return self._b.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeWeb:
    """url -> bytes | (bytes, content_type) | int (HTTP error code). Every request is logged."""
    def __init__(self, routes):
        self.routes, self.log = routes, []

    def __call__(self, url, timeout, file_download=False):
        self.log.append(url)
        if not fetch.host_allowed(url):
            raise fetch.NotAllowed("host not on the allowlist")
        r = self.routes.get(url)
        if r is None:
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        if isinstance(r, int):
            raise urllib.error.HTTPError(url, r, "error", {}, None)
        body, ctype = r if isinstance(r, tuple) else (r, "application/octet-stream")
        return FakeResp(body, ctype)


def _ing(folder: Path, pages: list[str], readme: str = "") -> dict:
    inv = []
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            inv.append({"path": p.relative_to(folder).as_posix(), "kind": "document", "size_bytes": p.stat().st_size,
                        "sha256": sha256(p)})
    return {"folder": str(folder), "main_pdf": "paper.pdf", "excluded": [], "readme_text": readme, "inventory": inv,
            "docs": [{"doc": "paper.pdf", "role": "paper",
                      "pages": [{"page": i + 1, "text": t} for i, t in enumerate(pages)]}]}


@pytest.fixture
def paper(tmp_path, monkeypatch):
    folder = tmp_path / "paper_folder"
    folder.mkdir()
    (folder / "paper.pdf").write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(config, "FETCH_DIR", str(tmp_path / "work"))
    monkeypatch.setattr(config, "FETCH", True)
    return folder


# ---------------------------------------------------------------- finding cited resources

ECOLOGY = ("Data availability. Raw counts are deposited in Zenodo (https://doi.org/10.5281/zenodo.7654321). "
           "Site photographs are at http://www.example-lab.org/photos. Analysis code: https://github.com/fieldlab/pollinators.git")
GENOMICS = ("Expression data were deposited in GEO under accession GSE123456 and raw reads in SRA (PRJNA555555). "
            "Genotypes are available through dbGaP (phs000123.v1.p1). Site records are archived in the LTER Data Portal: https://portal.\nlternet.edu/.")
PSYCH = ("Materials and data are on the OSF (osf.io/ab3cd). Participant-level data with identifiers are on Synapse "
         "(syn12345678). This study replicates Smith et al. (doi:10.1037/xge0000123).")


def test_finds_accessions_dois_and_urls_across_fields():
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [
        {"page": 1, "text": ECOLOGY}, {"page": 2, "text": GENOMICS}, {"page": 3, "text": PSYCH}]}], "readme_text": ""}
    got = {(r["kind"], r["id"]) for r in fetch.find_cited_resources(ing)}
    assert ("zenodo", "7654321") in got
    assert ("github", "fieldlab/pollinators") in got            # ".git" suffix removed
    assert ("geo", "GSE123456") in got and ("sra", "PRJNA555555") in got
    assert ("dbgap", "phs000123.v1.p1") in got
    assert ("osf", "ab3cd") in got and ("synapse", "syn12345678") in got
    assert not any("10.1037" in i for _, i in got)                # a cited article DOI is not a resource
    assert not any("example-lab.org/photos" in i for _, i in got)  # a plain web page is not a data location
    # a URL broken over a line end is rejoined
    assert any(k == "link" and i.startswith("https://portal.lternet.edu") for k, i in got)


def test_resource_cited_in_paper_and_readme_keeps_paper_page():
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 4, "text": "Data: 10.5281/zenodo.111111."}]}],
           "readme_text": "Download from https://zenodo.org/records/111111 and https://zenodo.org/records/222222"}
    res = {r["id"]: r for r in fetch.find_cited_resources(ing)}
    assert res["111111"]["cited_in"] == "paper" and res["111111"]["page"] == 4
    assert res["222222"]["cited_in"] == "readme"


@pytest.mark.parametrize("url,ok", [
    ("https://zenodo.org/api/records/1", True),
    ("https://ftp.ncbi.nlm.nih.gov/geo/series/GSE1nnn/GSE1000/suppl/", True),
    ("https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE1", True),
    ("https://www.ncbi.nlm.nih.gov/pubmed/12345", False),          # same host, not a data path
    ("https://pubpeer.com/publications/ABC", False),               # assessments of papers: never (rule 5b)
    ("https://retractionwatch.com/2019/01/01/x", False),
    ("https://www.nature.com/articles/s41586-019-1195-2", False),  # journal sites host corrections
    ("https://evil.zenodo.org.attacker.com/x.csv", False),
    ("ftp://ftp.ncbi.nlm.nih.gov/geo/x", False),
])
def test_allowlist(url, ok):
    assert fetch.host_allowed(url) is ok


def test_storage_hosts_only_as_redirect_targets():
    u = "https://prod-bucket.s3.eu-west-1.amazonaws.com/file.csv"
    assert not fetch.host_allowed(u) and fetch.host_allowed(u, redirect=True)
    assert not fetch.host_allowed("https://pubpeer.com/x", redirect=True)


# ---------------------------------------------------------------- downloading

def _zenodo(rec, files):
    return {f"https://zenodo.org/api/records/{rec}": json.dumps(
        {"files": [{"key": n, "size": len(b), "links": {"self": f"https://zenodo.org/records/{rec}/files/{n}"}}
                   for n, b in files.items()]}).encode(),
        **{f"https://zenodo.org/records/{rec}/files/{n}": b for n, b in files.items()}}


def test_end_to_end_download_profiles_and_cites_without_touching_folder(paper, monkeypatch):
    csv = b"plot_id,treatment,visits\n" + b"".join(f"P{i},{'warm' if i % 2 else 'ctrl'},{i}\n".encode() for i in range(150))
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("repo-main/analysis.py", "print(1)\n")
        z.writestr("repo-main/data/extra.tsv", "a\tb\n1\t2\n")
    web = FakeWeb({**_zenodo("7654321", {"counts.csv": csv}),
                   "https://api.github.com/repos/fieldlab/pollinators": json.dumps({"default_branch": "main", "size": 1}).encode(),
                   "https://codeload.github.com/fieldlab/pollinators/zip/refs/heads/main": zbuf.getvalue()})
    monkeypatch.setattr(fetch, "http_open", web)
    before = {p.name: sha256(p) for p in paper.rglob("*") if p.is_file()}
    S = {"paper_id": "eco", "ing": _ing(paper, [ECOLOGY])}
    fetch.fetch_cited(S)
    ing = S["ing"]
    # the paper folder is untouched; the work happens in a copy outside it
    assert {p.name: sha256(p) for p in paper.rglob("*") if p.is_file()} == before
    assert ing["source_folder"] == str(paper) and Path(ing["folder"]) != paper
    assert not Path(ing["folder"]).resolve().is_relative_to(paper.resolve())
    assert (Path(ing["folder"]) / "paper.pdf").exists()
    assert fetch.source_unchanged(ing)
    fetched = {e["path"]: e for e in ing["inventory"] if e.get("fetched")}
    counts = next(e for p, e in fetched.items() if p.endswith("counts.csv"))
    assert counts["source_url"] == "https://zenodo.org/records/7654321/files/counts.csv"
    assert counts["kind"] == "data" and counts["profile"]["tables"][0]["n_rows"] >= 150   # profiled like folder files
    assert any(p.endswith("analysis.py") and e["kind"] == "code" for p, e in fetched.items())   # archive unpacked
    assert all(p.startswith(fetch.FETCH_SUBDIR + "/") for p in fetched)
    st = {r["kind"]: r["status"] for r in S["fetch"]["resources"]}
    assert st["zenodo"] == "downloaded" and st["github"] == "downloaded"
    # only allowlisted hosts were contacted
    assert all(fetch.host_allowed(u) for u in web.log)


def test_controlled_access_and_login_pages_are_recorded_not_downloaded(paper, monkeypatch):
    text = ("Genotypes: dbGaP phs000123.v1.p1. Cell data: Synapse syn12345678. "
            "Tables: 10.5281/zenodo.1 and 10.5281/zenodo.2.")
    web = FakeWeb({**_zenodo("1", {"t.csv": b"x"}), "https://zenodo.org/records/1/files/t.csv": 403,
                   **_zenodo("2", {"u.csv": b"x"}),
                   "https://zenodo.org/records/2/files/u.csv": (b"<html>Sign in</html>", "text/html; charset=utf-8")})
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "ctl", "ing": _ing(paper, [text])}
    fetch.fetch_cited(S)
    st = {r["id"]: r["status"] for r in S["fetch"]["resources"]}
    assert st["phs000123.v1.p1"].startswith("cited but not publicly accessible")
    assert st["syn12345678"].startswith("cited but not publicly accessible")
    assert st["1"] == st["2"] == "cited but not publicly accessible"   # 403 and a login page
    assert not any("phs000123" in u or "syn12345678" in u for u in web.log)   # never even requested
    assert "source_folder" not in S["ing"]                                      # nothing fetched: original folder used


def test_size_caps_per_file_and_total(paper, monkeypatch):
    monkeypatch.setattr(config, "FETCH_MAX_FILE_MB", 1)
    monkeypatch.setattr(config, "FETCH_MAX_TOTAL_MB", 1.5)
    big, mid = b"a,b\n" + b"1,2\n" * (2**19), b"a,b\n" + b"3,4\n" * (225 * 1024)
    web = FakeWeb(_zenodo("9", {"a.csv": mid, "big.csv": big, "b.csv": mid}))
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "cap", "ing": _ing(paper, ["Data at 10.5281/zenodo.9"])}
    fetch.fetch_cited(S)
    r = S["fetch"]["resources"][0]
    assert [Path(f["path"]).name for f in r["files"]] == ["a.csv"]
    assert any("big.csv" in n and "per-file limit" in n for n in r["notes"])
    assert any("b.csv" in n and "limit" in n for n in r["notes"])
    assert "https://zenodo.org/records/9/files/big.csv" not in web.log          # size known: never downloaded


def test_readme_only_resource_not_fetched_by_default(paper, monkeypatch):
    web = FakeWeb(_zenodo("5", {"d.csv": b"a,b\n1,2\n"}))
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "rd", "ing": _ing(paper, ["No data statement."], readme="Data: https://zenodo.org/records/5")}
    fetch.fetch_cited(S)
    assert S["fetch"]["resources"][0]["status"].startswith("cited only in the README")
    assert web.log == []


def test_fetch_disabled_records_but_downloads_nothing(paper, monkeypatch):
    monkeypatch.setattr(config, "FETCH", False)
    web = FakeWeb(_zenodo("5", {"d.csv": b"a"}))
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "off", "ing": _ing(paper, ["Data: 10.5281/zenodo.5"])}
    fetch.fetch_cited(S)
    assert web.log == [] and S["fetch"]["resources"][0]["kind"] == "zenodo"


def test_zip_cannot_escape_its_folder(tmp_path):
    zp = tmp_path / "a" / "evil.zip"
    zp.parent.mkdir()
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("../../escaped.txt", "x")
        z.writestr("ok/data.csv", "a\n1\n")
    files = fetch.unpack(zp, 10 * 2**20)
    assert not (tmp_path / "escaped.txt").exists()
    assert [p.name for p in files] == ["data.csv"]


def test_redirect_outside_allowlist_is_refused():
    h = fetch._CheckedRedirect()
    with pytest.raises(fetch.NotAllowed):
        h.redirect_request(None, None, 302, "Found", {}, "https://pubpeer.com/publications/X")


def test_dossier_cites_source_url_and_lists_resources():
    from auditor.dossier import _src
    assert _src({"source_url": "https://zenodo.org/records/1/files/a.csv"}) == " (downloaded from https://zenodo.org/records/1/files/a.csv)"
    assert _src({"file": "local.csv"}) == ""


def test_pdf_line_breaks_footers_and_article_dois():
    page = ("Data are publicly available within the lab data system: http://\nfieldstation.example.edu/datazoo/data/sets. "
            "Downloaded from http://journal.example.org/\nDownloaded on May 1. "
            "Published online at https://doi.org/10.1234/abcd.5678.\nReceived 3 June.")
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 6, "text": page}]}], "readme_text": ""}
    ids = [r["id"] for r in fetch.find_cited_resources(ing)]
    assert "http://fieldstation.example.edu/datazoo/data/sets" in ids     # split right after 'http://'
    assert not any("Downloaded" in i or "Received" in i for i in ids)      # a footer word is not part of a URL
    assert not any("doi.org" in i for i in ids)                            # an article DOI is not a data location


def test_archive_members_with_too_long_paths_are_skipped_not_fatal(tmp_path):
    zp = tmp_path / "repo.zip"
    deep = "/".join(["very_long_directory_name_segment"] * 9) + "/file.py"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr(deep, "x = 1\n")
        z.writestr("repo/main.py", "print(1)\n")
    skipped = []
    files = fetch.unpack(zp, 10 * 2**20, skipped)
    assert [p.name for p in files] == ["main.py"] and skipped == [deep]


def test_install_scripts_are_never_entry_points(tmp_path):
    from auditor.authorcode import _entry_points
    for n in ("setup.py", "analysis.py", "pkg/__init__.py"):
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text("if __name__ == '__main__':\n    pass\n")
    assert _entry_points(tmp_path, ["setup.py", "analysis.py", "pkg/__init__.py"]) == ["analysis.py"]


def test_fetched_code_is_not_executed_by_default(monkeypatch, tmp_path):
    import asyncio
    from auditor import reproduce
    (tmp_path / "x.py").write_text("print(1)\n")
    S = {"ing": {"folder": str(tmp_path), "inventory": [
        {"path": "x.py", "kind": "code"},
        {"path": "_recheck_fetched/github_a_b/x_a/tool.py", "kind": "code", "fetched": True}]}, "failures": []}
    monkeypatch.setattr(config, "RUN_FETCHED_CODE", False)
    ran = []
    monkeypatch.setattr("auditor.authorcode.run_author_code", lambda folder, files, d: ran.extend(files) or [])
    asyncio.run(reproduce.reproduce(S, ledger=None))
    assert S["code_files"] == ["x.py"] and ran == ["x.py"] and S["fetched_code_not_run"] == 1


# ---------------------------------------------------------------- more repositories and publisher supplements

MORE = ("Bird counts are archived in the Harvard Dataverse (doi:10.7910/DVN/ABC123). Core temperatures: "
        "PANGAEA, https://doi.org/10.1594/PANGAEA.857451. Stream chemistry: EDI package knb-lter-hbr.208.9. "
        "Survey responses: Mendeley Data, 10.17632/abcde12345.2. Model code: Code Ocean, 10.24433/CO.1234567.v1. "
        "Panel data: ICPSR 10.3886/ICPSR36151.v2. Imaging: BioStudies S-BSST1234.")


def test_finds_repositories_across_fields():
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 2, "text": MORE}]}], "readme_text": ""}
    got = {(r["kind"], r["id"]) for r in fetch.find_cited_resources(ing)}
    assert ("dataverse", "ABC123") in got and ("pangaea", "857451") in got
    assert ("edi", "knb-lter-hbr.208") in got and ("mendeley", "abcde12345") in got
    assert ("codeocean", "10.24433/CO.1234567.v1") in got and ("icpsr", "10.3886/ICPSR36151.v2") in got
    assert ("biostudies", "S-BSST1234") in got


@pytest.mark.parametrize("text,ids", [
    # ecology: an LTER site's numbered datasets are EDI packages knb-lter-<site>.<n>
    ("Data reported here are publicly available within the PAL-LTER data system (datasets #219, 220, and 221).",
     {"knb-lter-pal.219", "knb-lter-pal.220", "knb-lter-pal.221"}),
    ("Hydrology records come from the HBR LTER dataset no. 1 and are open.", {"knb-lter-hbr.1"}),
])
def test_lter_site_dataset_numbers_name_edi_packages(text, ids):
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 1, "text": text}]}], "readme_text": ""}
    assert {r["id"] for r in fetch.find_cited_resources(ing) if r["kind"] == "edi"} == ids


def test_lter_without_dataset_numbers_names_no_package():
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 1, "text":
           "Fieldwork was supported by the PAL-LTER program; 219 nests were monitored."}]}], "readme_text": ""}
    assert not [r for r in fetch.find_cited_resources(ing) if r["kind"] == "edi"]


@pytest.mark.parametrize("url,ok", [
    # repositories added
    ("https://dataverse.harvard.edu/api/access/datafile/42?format=original", True),
    ("https://doi.pangaea.de/10.1594/PANGAEA.857451?format=textfile", True),
    ("https://pasta.lternet.edu/package/data/eml/knb-lter-pal/219/5/abc", True),
    ("https://www.ebi.ac.uk/ena/browser/api/fasta/PRJEB1", True),
    ("https://huggingface.co/datasets/org/x/resolve/main/a.csv", True),
    ("https://huggingface.co/org/model", False),
    # publisher supplementary FILES only
    ("https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0090081.s001&type=supplementary", True),
    ("https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-019-1195-2/MediaObjects/41586_2019_1195_MOESM3_ESM.xlsx", True),
    ("https://ars.els-cdn.com/content/image/1-s2.0-S0092867419300121-mmc2.pdf", True),
    ("https://www.biorxiv.org/content/biorxiv/early/2020/01/01/123/DC1/embed/media-1.csv", True),
    ("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC123456/bin/table_s2.tsv", True),
    ("https://www.pnas.org/doi/suppl/10.1073/pnas.1/suppl_file/pnas.1.sd01.xlsx", True),
    # never: article pages, article PDFs, notices, comment sites
    ("https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0090081", False),
    ("https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0090081&type=printable", False),
    ("https://journals.plos.org/plosone/article/comments?id=10.1371/journal.pone.0090081", False),
    ("https://www.nature.com/articles/s41586-019-1195-2.pdf", False),
    ("https://www.science.org/doi/10.1126/science.aar3247", False),
    ("https://www.thelancet.com/journals/lancet/article/PIIS0140-6736(20)30183-5/fulltext", False),
    ("https://pubpeer.com/publications/ABC.csv", False),
    ("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC123456/", False),
])
def test_allowlist_repositories_and_publisher_supplements(url, ok):
    assert fetch.host_allowed(url) is ok


def test_publisher_supplement_cited_in_paper_is_downloaded_but_a_web_page_is_refused(paper, monkeypatch):
    supp = "https://www.pnas.org/doi/suppl/10.1073/pnas.1/suppl_file/pnas.1.sd01.csv"
    page = "https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.1.s002&type=supplementary"
    text = f"Source data: {supp} . Survey instrument: {page} ."
    web = FakeWeb({supp: (b"site,count\nA,1\nB,2\n", "text/csv"),
                   page: (b"<html>Article</html>", "text/html; charset=utf-8")})
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "pub", "ing": _ing(paper, [text])}
    fetch.fetch_cited(S)
    st = {r["id"]: r for r in S["fetch"]["resources"]}
    assert st[supp]["status"] == "downloaded" and st[supp]["kind"] == "url"
    assert st[page]["status"].startswith("cited but not publicly accessible")      # a web page, not the file
    assert all(fetch.host_allowed(u) for u in web.log)


def test_dataverse_open_files_downloaded_restricted_recorded(paper, monkeypatch):
    api = "https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/ABC123"
    meta = {"data": {"latestVersion": {"files": [
        {"label": "counts.tab", "restricted": False, "dataFile": {"id": 7, "originalFileName": "counts.csv", "filesize": 20}},
        {"label": "ids.tab", "restricted": True, "dataFile": {"id": 8, "filesize": 10}}]}}}
    web = FakeWeb({api: json.dumps(meta).encode(),
                   "https://dataverse.harvard.edu/api/access/datafile/7?format=original": (b"a,b\n1,2\n", "text/csv")})
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "dv", "ing": _ing(paper, ["Data: doi:10.7910/DVN/ABC123"])}
    fetch.fetch_cited(S)
    r = S["fetch"]["resources"][0]
    assert r["status"] == "downloaded" and [Path(f["path"]).name for f in r["files"]] == ["counts.csv"]
    assert any("restricted" in n and "ids.tab" in n for n in r["notes"])
    assert not any("datafile/8" in u for u in web.log)


def test_edi_package_newest_revision_names_from_server_and_refusal(paper, monkeypatch):
    base = "https://pasta.lternet.edu/package"
    web = FakeWeb({f"{base}/eml/knb-lter-pal/219": b"3\n5\n4\n",
                   f"{base}/name/eml/knb-lter-pal/219/5": b"e1,Adelie penguin data\n",
                   f"{base}/data/eml/knb-lter-pal/219/5/e1": (b"id,mass\n1,3700\n2,3800\n", "text/csv"),
                   f"{base}/eml/knb-lter-pal/220": 403})
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "edi", "ing": _ing(paper, ["Available in the PAL-LTER data system (datasets #219 and 220)."])}
    fetch.fetch_cited(S)
    r = {x["id"]: x for x in S["fetch"]["resources"]}
    a = r["knb-lter-pal.219"]
    assert a["status"] == "downloaded" and a["revision"] == 5
    assert a["files"][0]["path"].endswith("Adelie_penguin_data.csv")       # extension from the server
    fetched = [e for e in S["ing"]["inventory"] if e.get("fetched")]
    assert fetched[0]["kind"] == "data"
    assert r["knb-lter-pal.220"]["status"].startswith("cited but not publicly accessible")   # 403 recorded


def test_controlled_and_no_api_repositories_never_requested(paper, monkeypatch):
    web = FakeWeb({})
    monkeypatch.setattr(fetch, "http_open", web)
    S = {"paper_id": "ctl2", "ing": _ing(paper, [MORE.split("Imaging")[0].split("Survey")[1]])}
    fetch.fetch_cited(S)
    st = {r["kind"]: r["status"] for r in S["fetch"]["resources"]}
    assert st["codeocean"].startswith("cited but not publicly accessible") and "account" in st["codeocean"]
    assert st["icpsr"].startswith("cited but not publicly accessible")
    assert "no documented public file API" in st["mendeley"]
    assert web.log == []


# ---------------------------------------------------------------- redirects from repository file endpoints
# These run the real urllib opener and redirect handler; only the HTTPS transport is fake (no network).

class FakeTransport(urllib.request.HTTPSHandler):
    """url -> ("redirect", location) | (bytes, content_type). Every request is logged."""
    def __init__(self, routes):
        super().__init__()
        self.routes, self.log = routes, []

    def https_open(self, req):
        url = req.full_url
        self.log.append(url)
        r = self.routes.get(url)
        hdrs = email.message.Message()
        if r is None:
            raise urllib.error.HTTPError(url, 404, "not found", hdrs, None)
        if r[0] == "redirect":
            hdrs["Location"] = r[1]
            resp = urllib.response.addinfourl(io.BytesIO(b""), hdrs, url, 302)
            resp.msg = "Found"
            return resp
        body, ctype = r
        hdrs["Content-Type"], hdrs["Content-Length"] = ctype, str(len(body))
        resp = urllib.response.addinfourl(io.BytesIO(body), hdrs, url, 200)
        resp.msg = "OK"
        return resp


@pytest.fixture
def transport(monkeypatch):
    def make(routes):
        t = FakeTransport(routes)
        monkeypatch.setattr(fetch, "TRANSPORT_HANDLERS", (t,))
        return t
    return make


CSV = b"id,score\n" + b"".join(f"{i},{i % 7}\n".encode() for i in range(50))
STORAGE = {
    "osf": ("https://osf.io/download/4ehtw/",
            "https://idvyorynw6xy.compat.objectstorage.us-ashburn-1.oraclecloud.com/osf-bucket/abc?sig=1"),
    "figshare": ("https://ndownloader.figshare.com/files/12345678",
                 "https://s3-eu-west-1.amazonaws.com/pfigshare-u-files/12345678/data.csv?X-Amz-Signature=x"),
    "zenodo": ("https://zenodo.org/records/7654321/files/data.csv",
               "https://storage.example-cloud.net/zenodo/7654321/data.csv?token=t"),
}


@pytest.mark.parametrize("repo", sorted(STORAGE))
def test_file_endpoint_follows_redirect_to_any_https_storage_host(repo, transport, tmp_path):
    start, storage = STORAGE[repo]
    assert fetch.is_repository_file_endpoint(start)
    t = transport({start: ("redirect", storage), storage: (CSV, "application/octet-stream")})
    got, dest = fetch._download(start, tmp_path / "data.csv", 10 * 2**20)
    assert dest.read_bytes() == CSV and got == len(CSV)
    assert t.log == [start, storage]


def test_osf_project_downloads_through_cloud_storage_end_to_end(paper, transport):
    storage = "https://bucket.objectstorage.example-cloud.com/osf/q5ut7?sig=1"
    listing = {"data": [{"attributes": {"name": "clean.csv", "kind": "file", "size": len(CSV)},
                         "links": {"download": "https://osf.io/download/q5ut7/"}}]}
    transport({"https://api.osf.io/v2/nodes/ern4u/files/osfstorage/": (json.dumps(listing).encode(), "application/json"),
               "https://osf.io/download/q5ut7/": ("redirect", storage), storage: (CSV, "text/csv")})
    S = {"paper_id": "osf", "ing": _ing(paper, ["Data and code: https://osf.io/ern4u/"])}
    fetch.fetch_cited(S)
    r = S["fetch"]["resources"][0]
    assert r["status"] == "downloaded" and r["files"][0]["source_url"] == "https://osf.io/download/q5ut7/"


@pytest.mark.parametrize("body,ctype,name", [
    (b"<html><body>Sign in</body></html>", "text/html; charset=utf-8", "data.csv"),
    (b"<!DOCTYPE html><html>report</html>", "text/html", "report.html"),        # even a file named .html
    (b"  <!doctype html><title>Access denied</title>", "application/octet-stream", "data.csv"),   # sniffed
])
def test_storage_host_web_page_is_refused(body, ctype, name, transport, tmp_path):
    start, storage = STORAGE["zenodo"]
    transport({start: ("redirect", storage), storage: (body, ctype)})
    with pytest.raises(PermissionError):
        fetch._download(start, tmp_path / name, 10 * 2**20)
    assert not (tmp_path / name).exists()


def test_storage_host_file_over_size_limit_is_refused(transport, tmp_path):
    start, storage = STORAGE["figshare"]
    transport({start: ("redirect", storage), storage: (b"a,b\n" + b"1,2\n" * 4096, "text/csv")})
    with pytest.raises(fetch.TooBig):
        fetch._download(start, tmp_path / "big.csv", 1024)
    assert not (tmp_path / "big.csv").exists()


@pytest.mark.parametrize("start", [
    "https://zenodo.org/records/7654321",                    # landing page, not a file endpoint
    "https://api.osf.io/v2/nodes/ern4u/files/osfstorage/",   # metadata API
    "https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0279720.s001&type=supplementary",   # publisher
])
def test_redirect_off_allowlist_still_refused_unless_from_a_repository_file_endpoint(start, transport, tmp_path):
    assert not fetch.is_repository_file_endpoint(start)
    t = transport({start: ("redirect", "https://pubpeer.com/publications/X")})
    with pytest.raises(fetch.NotAllowed):
        fetch._download(start, tmp_path / "x.csv", 10 * 2**20)
    assert t.log == [start]                              # requested, but the redirect was not followed


def test_metadata_request_to_a_file_endpoint_does_not_open_redirects(transport):
    start, storage = STORAGE["osf"]
    t = transport({start: ("redirect", storage), storage: (CSV, "text/csv")})
    with pytest.raises(fetch.NotAllowed):
        fetch.http_open(start, 5)                        # not a file download: allowlist rule applies
    assert t.log == [start]


def test_file_endpoint_redirect_to_plain_http_is_refused(transport, tmp_path):
    start, _ = STORAGE["osf"]
    t = transport({start: ("redirect", "http://storage.example-cloud.net/x.csv")})
    with pytest.raises(fetch.NotAllowed):
        fetch._download(start, tmp_path / "x.csv", 10 * 2**20)
    assert t.log == [start]
