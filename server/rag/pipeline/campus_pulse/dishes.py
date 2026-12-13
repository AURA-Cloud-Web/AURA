"""Shared dish tags for review submission and cuisine filters.

Use the menu item rather than the venue's specialty. Leave ambiguous dishes
available for venue rankings without assigning them to a regional cuisine.
"""
CUISINES = {
    "south indian": ("mysore masala dosa", "mysore sada dosa", "onion masala dosa",
                     "masala dosa", "plain dosa", "sada dosa", "dosa", "idli", "uttapam", "medu vada"),
    "north indian": ("chole bhature", "chole kulche", "paneer tikka masala", "paneer butter masala",
                     "paneer paratha", "aloo paratha", "paratha", "rajma masala", "dal makhani", "malai kofta"),
    "gujarati": ("thepla", "dhokla", "khaman", "patra", "khandvi", "sev khamani", "dabeli"),
    "chinese": ("schezwan noodles", "chinese noodles", "noodles", "manchurian", "spring roll", "fried rice"),
    "italian": ("pizza", "pasta", "garlic bread", "panini"),
    "mexican": ("mexican rice", "mexican burger", "tacos", "burrito"),
    "maharashtrian": ("pav bhaji", "vada pav", "misal pav"),
}
OTHER = ("samosa", "thali", "sandwich", "biryani", "poha", "dal", "ice cream", "burger",
         "maggi", "french fries", "tea", "coffee", "pani puri", "bhel puri", "khichadi", "puff")
DISHES = tuple(sorted((*OTHER, *(dish for dishes in CUISINES.values() for dish in dishes)),
                      key=len, reverse=True))
