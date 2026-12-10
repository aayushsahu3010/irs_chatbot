"""Tests for website-matching directory organization (core/organize_by_url.py)."""
import json
from pathlib import Path
from core.organize_by_url import sanitize_folder_name, url_to_hierarchy, organize_pipeline_documents


def test_sanitize_folder_name():
    assert sanitize_folder_name("circulars/2024") == "circulars_2024"
    assert sanitize_folder_name("a:b*c?d<e>f|g") == "a_b_c_d_e_f_g"
    assert sanitize_folder_name("  spaced  name  ") == "spaced_name"
    assert sanitize_folder_name("") == "unnamed"


def test_url_to_hierarchy_nested():
    url = "https://gad.cg.gov.in/circulars/2024/order_123.pdf"
    domain, folders, filename = url_to_hierarchy(url)
    assert domain == "gad.cg.gov.in"
    assert folders == ["circulars", "2024"]
    assert filename == "order_123.pdf"


def test_url_to_hierarchy_root_and_query():
    url = "https://gad.cg.gov.in/rti?dept=admin"
    domain, folders, filename = url_to_hierarchy(url)
    assert domain == "gad.cg.gov.in"
    assert "root" in folders
    assert "dept=admin" in folders
    assert filename == "rti"


def test_url_to_hierarchy_empty():
    domain, folders, filename = url_to_hierarchy("")
    assert folders == ["unlinked"]
    assert filename == "document"


def test_organize_pipeline_mock(tmp_path: Path, monkeypatch):
    # Setup mock pipeline data directory
    mock_data = tmp_path / "data" / "mock_pipe"
    mock_data.mkdir(parents=True)
    
    docs_json = {
        "documents": [
            {
                "id": "doc1",
                "doc_dir": "hash_doc1",
                "original_name": "circular_2024.pdf",
                "source_url": "https://gad.cg.gov.in/circulars/2024/circular_2024.pdf",
                "status": "processed",
                "indexed": True,
                "chunk_count": 12,
            },
            {
                "id": "doc2",
                "doc_dir": "hash_doc2",
                "original_name": "rti_manual.pdf",
                "source_url": "https://gad.cg.gov.in/rti/manual.pdf",
                "status": "processed",
                "indexed": False,
                "chunk_count": 5,
            }
        ]
    }
    (mock_data / "documents.json").write_text(json.dumps(docs_json), encoding="utf-8")
    
    # Create fake input pdfs & markdowns
    input_pdfs = mock_data / "input_pdfs"
    input_pdfs.mkdir()
    (input_pdfs / "hash_doc1.pdf").write_bytes(b"%PDF-1.4 test")
    
    stage2 = mock_data / "stage2" / "hash_doc1"
    stage2.mkdir(parents=True)
    (stage2 / "structured.md").write_text("# Doc 1 Content", encoding="utf-8")
    
    # Run organize
    import core.organize_by_url as org_mod
    monkeypatch.setattr(org_mod, "_REPO_ROOT", tmp_path)
    
    out_dir = mock_data / "site_structure"
    stats = organize_pipeline_documents(pipeline="mock_pipe", output_dir=out_dir, mode="copy")
    
    assert stats["total"] == 2
    assert stats["organized"] == 2
    assert stats["pdfs_linked"] == 1
    assert stats["mds_linked"] == 1
    
    # Check that folders exist
    circ_dir = out_dir / "gad.cg.gov.in" / "circulars" / "2024"
    assert circ_dir.exists()
    assert (circ_dir / "circular_2024.pdf").exists()
    assert (circ_dir / "circular_2024.md").exists()
    assert (circ_dir / "circular_2024_meta.json").exists()
    
    rti_dir = out_dir / "gad.cg.gov.in" / "rti"
    assert rti_dir.exists()
    assert (rti_dir / "manual_meta.json").exists()
    
    # Check SITE_MAP.md
    sitemap = out_dir / "SITE_MAP.md"
    assert sitemap.exists()
    sitemap_text = sitemap.read_text(encoding="utf-8")
    assert "gad.cg.gov.in" in sitemap_text
    assert "circulars" in sitemap_text
    assert "circular_2024" in sitemap_text
