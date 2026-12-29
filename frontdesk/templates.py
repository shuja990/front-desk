"""Starting points for common businesses, so nobody faces an empty page."""

from typing import Any

TEMPLATES: dict[str, dict[str, Any]] = {
    "dental": {
        "type": "dental clinic",
        "color": "navy",
        "about": "A friendly dental clinic for adults and children.",
        "emergency_words": "severe pain, swollen face, knocked out tooth",
        "emergency_message": "That sounds urgent. If you have trouble breathing or bleeding that will not stop, "
                             "call your local emergency number now. I've alerted our team as well.",
        "services": [("Check-up", 30, "$60", "Exam and advice"), ("Cleaning", 45, "$85", ""),
                     ("Filling", 60, "$140", "One filling")],
        "faqs": [("Do you treat children?", "Yes, from age three."),
                 ("Is there parking?", "Yes, free parking behind the building."),
                 ("What if I need to cancel?", "Please give us 24 hours' notice.")],
    },
    "salon": {
        "type": "hair salon",
        "color": "plum",
        "about": "A relaxed salon for cuts, colour and styling.",
        "services": [("Haircut", 45, "$45", ""), ("Colour", 120, "$120", "Includes a blow dry"),
                     ("Blow dry", 30, "$30", "")],
        "faqs": [("Do you take walk-ins?", "Yes, if a chair is free. Booking is safer."),
                 ("Do I need a patch test?", "Yes, 48 hours before your first colour.")],
    },
    "garage": {
        "type": "car garage",
        "color": "clay",
        "about": "Servicing, repairs and tyres for all makes.",
        "services": [("Full service", 120, "$220", ""), ("Brake check", 30, "$25", ""),
                     ("Tyre change", 60, "$40", "Price per tyre, tyre not included")],
        "faqs": [("Can I wait while you work?", "Yes, there is a waiting room with coffee."),
                 ("Do you do electric cars?", "Yes, tyres, brakes and servicing.")],
    },
    "tutor": {
        "type": "tutoring service",
        "color": "forest",
        "about": "One to one lessons for school students, online or in person.",
        "services": [("Trial lesson", 30, "$0", "For new students"), ("Maths lesson", 60, "$40", ""),
                     ("English lesson", 60, "$40", "")],
        "faqs": [("What ages do you teach?", "Ages 8 to 18."), ("Are lessons online?", "Online or in person.")],
    },
    "blank": {"services": [], "faqs": []},
}
