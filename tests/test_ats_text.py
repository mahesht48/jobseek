"""Read the CV PDF back the way an ATS does (plain text extraction) and check nothing is lost: every word whole
(no ligature glyphs: "produc on", "conﬁgurable"), contact details intact, sections in the standard order."""
import re

from pypdf import PdfReader

from app.pdf import render_pdf
from app.tailor.tailor import resume_html

PROFILE = {
    "personal": {"first_name": "Asha", "last_name": "K", "email": "asha.k@example.com", "phone": "+91 90000 00000",
                 "linkedin": "linkedin.com/in/asha-k", "github": "github.com/asha-k", "location": "Kochi, India"},
    "skills": {"AI & LLM": ["Retrieval-Augmented Generation (RAG)", "Agentic Workflows", "LLM Function Calling"],
               "Backend Development": ["Django REST Framework (DRF)", "Asynchronous Programming (AsyncIO)"]},
    "experience": [{"company": "Acme", "title": "AI Engineer", "location": "Kochi, India", "start": "2025-06",
                    "end": "present", "bullets": ["Built a configurable, multi-tenant platform for production "
                                                  "Generative AI applications with optimised software workflows."]}],
    "education": [{"school": "College", "degree": "B.E.", "start": "2018-08", "year": "2022"}],
    "certifications": ["Python Certification"],
}
OUT = {"headline": "AI Engineer", "summary": "Artificial intelligence engineer: efficient, effective, affiliated "
       "with fifty official offices.", "skills": ["Retrieval-Augmented Generation (RAG)", "Agentic Workflows",
                                                  "LLM Function Calling", "Django REST Framework (DRF)"],
       "projects": [{"name": "Moxo Bot", "stack": ["Python"], "bullets": ["Fine-tuned retrieval settings."]}]}


def _text(tmp_path) -> str:
    # Skills shaped as the profile loader does (flat list + categories).
    p = {**PROFILE, "skill_categories": PROFILE["skills"],
         "skills": [s for group in PROFILE["skills"].values() for s in group]}
    pdf = tmp_path / "cv.pdf"
    render_pdf(resume_html(p, OUT), str(pdf))
    return "\n".join(page.extract_text() for page in PdfReader(str(pdf)).pages)


def test_ats_reads_every_word(tmp_path):
    t = _text(tmp_path)
    assert not re.search("[ﬀ-ﬆ]", t), "ligature glyphs in the PDF text"
    flat = " ".join(t.split())
    for word in ["configurable", "multi-tenant", "production", "Generative", "applications", "optimised", "software",
                 "workflows", "Artificial", "efficient", "effective", "affiliated", "fifty", "official", "offices",
                 "Fine-tuned", "settings", "Retrieval-Augmented Generation (RAG)", "Agentic Workflows",
                 "LLM Function Calling"]:
        assert word in flat, word
    for contact in ["asha.k@example.com", "+91 90000 00000", "linkedin.com/in/asha-k", "github.com/asha-k"]:
        assert contact in flat, contact
    # Reading order: each bullet right under its own entry, sections in the standard order.
    order = [flat.index(h) for h in ["SUMMARY", "TECHNICAL SKILLS", "EXPERIENCE", "Acme", "• Built a configurable",
                                     "PROJECTS", "Moxo Bot", "• Fine-tuned", "EDUCATION", "CERTIFICATIONS",
                                     "• Python Certification"]]
    assert order == sorted(order)
    assert "\ufffd" not in t
