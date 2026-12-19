"""Immediate first aid for reported mammal bites, independent of model availability."""
import re

_ANIMAL = r"(?:monkeys?|macaques?|dogs?|pupp(?:y|ies)|cats?|kittens?|bandar(?:iya)?|langoor|langur|kutt[ae]|billi)"
_BITE = r"(?:bit(?:ten|es?)?|scratched|ka+t(?:a|aa|i)?)"
_REPORT = re.compile(
    rf"\b{_ANIMAL}\b(?:\s+[\w'-]+){{0,5}}\s+\b{_BITE}\b|"
    rf"\b(?:bitten|scratched|bit|bite)\s+(?:by|from)\s+(?:(?:a|the|an|stray)\s+){{0,2}}{_ANIMAL}\b",
    re.I,
)
_HINDI = re.compile(r"\b(?:bandar(?:iya)?|langoor|langur|kutt[ae]|billi|mujhe|mereko|kya|ka+t(?:a|aa|i)?)\b", re.I)


def reports_animal_bite(query):
    match = _REPORT.search(query or "")
    return bool(match and not re.search(r"\b(?:not|never|didn't|nahi|nahin)\b", match[0], re.I))


def animal_bite_response(query):
    if not reports_animal_bite(query):
        return None
    if _HINDI.search(query):
        answer = (
            "**Abhi hospital ki emergency mein jao.** Agar bahut khoon beh raha hai, saaf kapde se "
            "zor se dabao aur **112** par call karo.\n\n"
            "Ghaav ko sabun aur behte paani se **kam se kam 15 minute** dholo. "
            "Doctor se turant rabies vaccine, rabies immunoglobulin aur tetanus ke baare mein poochho. "
            "Symptoms ka intezaar mat karo.\n\n"
            "Campus par kisi dost se hostel supervisor **079-68261544** ya security **079-68261566** "
            "ko ambulance ke liye call karwao. Jawab ka intezaar karke ilaaj mein deri mat karo."
        )
    else:
        answer = (
            "**Go to an emergency department now.** For heavy bleeding, press firmly with a clean cloth "
            "and call **112** in India.\n\n"
            "Wash the wound with soap and running water for **at least 15 minutes**. "
            "Get urgent assessment for rabies vaccination, rabies immunoglobulin and tetanus protection. "
            "Do not wait for symptoms.\n\n"
            "On campus, ask someone to call the hostel supervisor **079-68261544** or security "
            "**079-68261566** for ambulance assistance. Do not delay treatment waiting for a reply."
        )
    return {
        "answer": answer,
        "is_personal_data": True,
        "sources": [
            {"title": "DAU medical emergency procedures and contacts",
             "path": "data/student_services/medical_assistance_sop.md",
             "url": "https://www.daiict.ac.in/sites/default/files/other-files/SOP-Healthcare-Facilities-and-Medical-Emergencies.pdf"},
            {"title": "WHO guidance on rabies exposure", "url": "https://www.who.int/news-room/fact-sheets/detail/rabies"},
        ],
    }
