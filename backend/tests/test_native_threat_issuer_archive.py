"""Offline public-source fixtures; no live requests, alerts or orders."""
import asyncio
from datetime import datetime
from io import BytesIO

import httpx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.domains.portfolio_events.native_threat_collection import (
    BPCL_ARCHIVE, get_document_bytes, issuer_context, read_context_documents,
)
from app.domains.portfolio_events.native_threat_pdf import extract_pdf_text

CUT = datetime.fromisoformat("2026-12-26T13:30:58.794326+05:30")
CHECK = datetime.fromisoformat("2026-12-26T14:00:00+05:30")
FILING = "https://www.bharatpetroleum.in/images/files/SEintimationpressrelease23122026sd.pdf"
ARCHIVE = b"""<html><body>
<p class="date">23rd December 2026</p><p><strong><a href="/images/files/SEintimationpressrelease23122026sd.pdf">Press release</a></strong></p>
<p class="date">18th December 2026</p><p><a href="/images/files/stexinimationtaxscn181226sd.pdf">Tax show cause notice</a></p>
<p class="date">23rd December 2026</p><p><a href="/images/files/SEintimationpressrelease23122026sd.pdf">Duplicate</a></p>
<p class="date">26th December 2026</p><p><a href="/images/files/today.pdf">Time unknown</a></p>
<p class="date">17th December 2026</p><p><a href="/images/files/old.pdf">Old</a></p>
<p class="date">22nd December 2026</p><p><a href="//untrusted.invalid/images/files/a.pdf">Bad</a></p>
<p class="date">22nd December 2026</p><p><a href="/images/files/../a.pdf">Bad</a></p>
<p class="date">22nd December 2026</p><p><a href="/images/files/a.pdf?q=1">Bad</a></p>
<p class="date">22nd December 2026</p><p><a href="/images/files/a.pdf">Ambiguous</a><a href="/images/files/b.pdf">Ambiguous</a></p>
</body></html>"""


def row(listing="NSE:BPCL", identity="INE029A01011"):
    return {"listing": listing, "identity": identity}


def test_bpcl_date_only_archive_preserves_both_disclosures():
    for listing in ("NSE:BPCL", "BSE:BPCL"):
        results = issuer_context(row(listing), ARCHIVE, BPCL_ARCHIVE, CHECK, CUT)
        assert len(results) == 2
        first, second = results
        assert first["source_url"] == FILING
        assert first["publication_date"] == "2026-12-23"
        assert second["publication_date"] == "2026-12-18"
        assert "Before frozen assessment window" in second["exclusion"]
        for item in results:
            assert item["listing"] == listing
            assert item["published_at"] is None
            assert item["critical_eligible"] is False
            assert item["index_url"] == BPCL_ARCHIVE
            assert "document_sha256" not in item


def test_bpcl_archive_never_guesses_identity():
    assert not issuer_context(row(identity="INE000000000"), ARCHIVE, BPCL_ARCHIVE, CHECK, CUT)
    assert not issuer_context(row("NSE:OTHER"), ARCHIVE, BPCL_ARCHIVE, CHECK, CUT)


def test_only_known_bpcl_path_case_redirect():
    async def run():
        for location, success in [
            (FILING.lower(), True),
            ("https://untrusted.invalid/images/files/SEintimationpressrelease23122026sd.pdf", False),
            ("https://www.bharatpetroleum.in/images/files/other.pdf", False),
            ("/images/files/../x.pdf", False),
        ]:
            item = issuer_context(row(), ARCHIVE, BPCL_ARCHIVE, CHECK, CUT)[0]
            calls = []
            def send(request):
                calls.append(str(request.url))
                if len(calls) == 1:
                    return httpx.Response(301, headers={"Location": location})
                return httpx.Response(200, content=b"%PDF-fixture")
            async with httpx.AsyncClient(transport=httpx.MockTransport(send), follow_redirects=False) as client:
                try:
                    raw = await get_document_bytes(client, item)
                except httpx.HTTPStatusError:
                    assert not success
                    assert calls == [FILING]
                    assert item["source_url"] == FILING
                else:
                    assert success and raw == b"%PDF-fixture"
                    assert calls == [FILING, location]
                    assert item["archive_source_url"] == FILING
                    assert item["source_url"] == location
                    assert item["published_at"] is None
    asyncio.run(run())


def test_context_timeout_preserves_success_and_failure():
    records = [{}, {}, {"document_error": "HTTP 403"}]
    async def document(item):
        if item is records[0]:
            item["document_sha256"] = "fixture"
        else:
            item["retrieved_sha256"] = "downloaded-before-parser-timeout"
            await asyncio.sleep(60)
    assert asyncio.run(read_context_documents(records, document, timeout=.02)) == 1
    assert records[0]["document_sha256"] == "fixture"
    assert "deadline" in records[1]["document_error"]
    assert records[1]["retrieved_sha256"] == "downloaded-before-parser-timeout"
    assert "document_sha256" not in records[1]
    assert records[2]["document_error"] == "HTTP 403"


def pdf(text=None, *, pages=1, encrypted=False):
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=612, height=792)
        if text:
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 12 Tf 20 700 Td (" + text.encode("ascii") + b") Tj ET")
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("fixture")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_bounded_pdf_text_without_poppler():
    factual = "Synthetic issuer proposed tax notice; not a final penalty."
    assert factual in extract_pdf_text(pdf(factual))


def test_pdf_genuine_no_text_and_bounds_fail_closed():
    for raw in (b"", b"%PDF-broken", b"%PDF-" + b"x" * 2_000_000,
                pdf(), pdf("text", pages=31), pdf("text", encrypted=True)):
        assert extract_pdf_text(raw) == ""


def test_date_only_document_cannot_be_promoted_to_score_or_alert():
    from app.domains.portfolio_events.native_threat_evidence import Assessment, evaluate_row

    expected = {**row(), "row_id": "1", "held": True}
    item = issuer_context(expected, ARCHIVE, BPCL_ARCHIVE, CHECK, CUT)[0]
    item["document_sha256"] = "a" * 64
    item["excerpt"] = "A synthetic proposed tax penalty, not a final award."
    submission = Assessment(row_id="1", listing=expected["listing"], identity=expected["identity"],
                            recommendation="Urgent Exit Review", likelihood=5, impact=5, confidence="high",
                            analysis="The date-only issuer evidence cannot establish the time of publication.",
                            sources=[dict(url=item["source_url"], published_at="2026-12-23T10:10:47+05:30",
                                          checked_at=CHECK, fact=item["excerpt"])])
    result = evaluate_row(expected, submission, market="india", cutoff=CUT, now=CHECK, archived={},
                          evidence={"indices": [], "context_records": [item], "digest": "a" * 64})
    assert result["recommendation"] == "Unverified"
    assert result["score"] is None and "alert" not in result
    assert not any(source["archive_match"] for source in result["sources"])


def test_reviewed_pdf_bundle_matches_pinned_distribution():
    """Independently compare every shipped source byte with CI's installed pin."""
    import hashlib
    from importlib.metadata import distribution
    from zipfile import ZipFile
    from app.domains.portfolio_events.native_threat_pdf import (
        PARSER_BUNDLE, PARSER_BUNDLE_SHA256, PARSER_VERSION,
    )

    dist = distribution("pypdf")
    assert dist.version == PARSER_VERSION
    assert hashlib.sha256(PARSER_BUNDLE.read_bytes()).hexdigest() == PARSER_BUNDLE_SHA256
    metadata = f"pypdf-{PARSER_VERSION}.dist-info/"
    expected = {str(f): f for f in dist.files if f.hash and (
        str(f).startswith("pypdf/") or str(f) in {
            metadata + "METADATA", metadata + "licenses/LICENSE"
        })}
    with ZipFile(PARSER_BUNDLE) as archive:
        assert len(archive.namelist()) == len(expected)
        assert set(archive.namelist()) == set(expected)
        for name, entry in expected.items():
            assert archive.read(name) == entry.locate().read_bytes()


def test_missing_or_altered_bundle_is_not_replaced_by_site_packages(tmp_path):
    import shutil
    import subprocess
    import sys
    from app.domains.portfolio_events import native_threat_pdf as parser

    copy = tmp_path / "native_threat_pdf.py"
    shutil.copyfile(parser.__file__, copy)
    archive = tmp_path / "vendor" / parser.PARSER_BUNDLE.name
    archive.parent.mkdir()
    for corrupt in (False, True):
        if corrupt:
            archive.write_bytes(b"tampered zip")
        else:
            assert not archive.exists()
        result = subprocess.run([sys.executable, "-I", "-S", str(copy)],
                                input=pdf("This source is not available."),
                                stdout=subprocess.PIPE, timeout=5)
        assert result.returncode != 0 and not result.stdout
