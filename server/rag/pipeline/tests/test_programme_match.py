import pytest

from pipeline.retrieval import programme_match as pm

TITLES = {
    "mnc": "B.Tech. (MnC)",
    "ict": "B.Tech. (ICT)",
    "ict-cs": "B.Tech. (Honours) in ICT with minor in Computational Science",
    "csai": "B.Tech. (CS and AI)",
    "mtech-ict": "M.Tech. (ICT) - All India Category",
    "msc-it": "Admissions - M.Sc. (IT)",
    "msc-ds": "M.Sc. (Data Science)",
    "fees": "Undergraduate Admissions – All India Category",
}
PAGES = [{"id": key, "metadata": {"title": title}} for key, title in TITLES.items()]


def kept(query, pages=PAGES):
    return {c["id"] for c in pm.without_other_programmes(query, pages)}


@pytest.mark.parametrize("title, programme", [
    ("B.Tech. (MnC)", "btech-mnc"),
    ("Academic Requirements for the B.Tech (ICT) Program", "btech-ict"),
    ("Academic Requirements BTech ICT-CS 2021 wef Autumn 2021-22", "btech-ict-cs"),
    ("B.Tech. (Honours) in ICT with Minor in Robotics and Autonomous Systems", "btech-ict-ras"),
    ("B.Tech. (ECE-AI)", "btech-ece-ai"),
    ("Academic Requirements MTech(CS&ML) Program wef 2021 22", "mtech-csml"),
    ("Academic Requirements for the MDes Program in Communication Design — MDes (CD)", "mdes-cd"),
    ("BS–MS (Information Technology) Admissions", "bsms-it"),
])
def test_page_titles_name_one_programme(title, programme):
    assert pm.programmes_in(title) == {programme}


@pytest.mark.parametrize("text", [
    "Top MNC companies that hired from DAU", "Is the library open? It is late.",
    "Who teaches data science?", "Hostel rules",
])
def test_ordinary_text_names_no_programme(text):
    assert pm.programmes_in(text) == set()
    assert pm.with_page_names(text) == text


def test_the_name_used_by_the_pages_is_added_once():
    assert pm.with_page_names("What is the curriculum of the Mathematics and Computing programme at DAU?") == (
        "What is the curriculum of the Mathematics and Computing (MnC) programme at DAU?")
    assert pm.with_page_names("B.Tech (Maths and Computing) fees") == "B.Tech (Maths and Computing) (MnC) fees"
    already = "Is Mathematics and Computing (MnC) a good branch?"
    assert pm.with_page_names(already) == already


def test_pages_about_other_programmes_are_dropped():
    assert kept("Core subjects of Mathematics and Computing?") == {"mnc", "fees"}
    assert kept("Core subjects of B.Tech ICT?") == {"ict", "fees"}
    assert kept("Compare B.Tech ICT and MnC") == {"ict", "mnc", "fees"}


@pytest.mark.parametrize("query, needed", [
    ("Should I choose MSc IT or DS?", {"msc-it", "msc-ds"}),
    ("Is MnC better than ICT?", {"mnc", "ict", "mtech-ict"}),
    ("What minors can B.Tech ICT students take?", {"ict", "ict-cs"}),
])
def test_subjects_named_without_a_degree_are_kept(query, needed):
    assert needed <= kept(query)


@pytest.mark.parametrize("query", [
    "Can an MnC student change to another branch?", "How does MnC compare with other programmes?",
    "What programmes does DAU offer?",
])
def test_open_questions_keep_every_page(query):
    assert kept(query) == set(TITLES)


def test_nothing_is_dropped_without_a_page_about_the_named_programme():
    pages = [c for c in PAGES if c["id"] != "mnc"]
    assert kept("Core subjects of Mathematics and Computing?", pages) == set(TITLES) - {"mnc"}


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("AURA_RAG_PROGRAMME_NAMES", raising=False)
    assert not pm.enabled()
