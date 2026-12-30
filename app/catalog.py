"""What fish are worth and what the trader sells. Prices are in cents."""

# name: lightest and heaviest in grams, cents for a kilogram. Matches FISH in the game's fishing.gd.
FISH = {
	"Tilapia": (300, 2000, 250),
	"Carp": (800, 7000, 200),
	"Catfish": (500, 4000, 300),
	"Freshwater goby": (50, 300, 400),
	"Trout": (400, 3500, 800),
	"Black bass": (600, 4000, 600),
	"Salmon": (1500, 9000, 1200),
	"Golden koi": (1000, 5000, 4000),
	"Bangus (milkfish)": (400, 3000, 400),
	"Galunggong": (100, 500, 300),
	"Red snapper": (800, 6000, 1000),
	"Tuna": (4000, 40000, 1500),
	"Old boot": (600, 900, 0),
}
LEAST_VALUE = 50

# "slot:choice" is one choice of the farmer's look in the game's character.gd.
SHOP = {
	"hat:straw": ("Straw hat", 4500),
	"hat:cap": ("Cap", 4000),
	"hat:beanie": ("Beanie", 4000),
	"hat:bucket": ("Bucket hat", 5000),
	"hat:ranger": ("Ranger hat", 8000),
	"hat:hood": ("Hood", 9000),
	"hat:leafhood": ("Leaf hood", 12000),
	"outfit:vest": ("Vest", 6000),
	"outfit:suspenders": ("Suspenders", 5000),
	"outfit:apron": ("Apron", 7000),
	"outfit:tunic": ("Tunic", 11000),
	"outfit:furvest": ("Fur vest", 15000),
	"outfit:robe": ("Robe", 18000),
	"pattern:plaid": ("Plaid shirt", 3500),
	"gloves:true": ("Gloves", 3000),
	"backpack:satchel": ("Satchel", 6500),
	"backpack:true": ("Backpack", 9000),
	"backpack:quiver": ("Quiver", 7500),
	"tool:bucket": ("Bucket", 2000),
	"tool:bread": ("Bread", 1500),
	"tool:cane": ("Cane", 2500),
	"tool:lantern": ("Lantern", 5500),
	"tool:watering_can": ("Watering can", 4000),
	"tool:shovel": ("Shovel", 4500),
	"tool:axe": ("Axe", 6000),
	"tool:pickaxe": ("Pickaxe", 7000),
	"tool:hammer": ("Hammer", 5000),
	"tool:crook": ("Shepherd's crook", 5500),
	"tool:staff": ("Staff", 10000),
	"tool:bow": ("Bow", 12500),
	"tool:sword": ("Sword", 20000),
	# Dances. The part after "emote:" names a file in the game's assets/emotes.
	"emote:samba": ("Brazilian dance", 15000),
	"emote:galing": ("Galing kong sumayaw", 15000),
	"emote:gentleman": ("Gentleman", 15000),
	"emote:chinese": ("Chinese dance", 15000),
}

# Everybody has these.
FREE = {
	"hat:none", "outfit:none", "outfit:overalls", "pattern:plain", "gloves:false", "backpack:false",
	"tool:none", "tool:fishing_rod",
}
SOLD_SLOTS = {"hat", "outfit", "pattern", "gloves", "backpack", "tool"}

# The body and the colours are free to change.
FREE_CHOICES = {
	"hair": ("short", "long", "spiky", "none", "braids", "swept", "balding"),
	"beard": (False, True, "long"),
	"child": (False, True),
	"skin": range(5),
	"hair_color": range(8),
	"shirt": range(7),
	"vest_color": range(6),
	"pants": range(6),
	"hat_color": range(6),
	"boots_color": range(4),
}
STARTER_LOOK = {
	"preset": "Custom", "outfit": "overalls", "pattern": "plain", "hat": "none", "hair": "short", "beard": False,
	"backpack": False, "gloves": False, "child": False, "tool": "none", "skin": 1, "hair_color": 0,
	"shirt": 1, "vest_color": 0, "pants": 1, "hat_color": 0, "boots_color": 0,
}


def fish_value(name: str, grams: int) -> int:
	return max(round(FISH[name][2] * grams / 1000), LEAST_VALUE)


def item_id(slot: str, choice: object) -> str:
	return f"{slot}:{str(choice).lower()}"


def clean_look(look: dict, owned: set[str]) -> dict | None:
	"""The look with only known choices, or None if it uses something the player has not bought."""
	clean = dict(STARTER_LOOK)
	for key, value in look.items():
		if key == "preset":
			clean[key] = str(value)[:30]
		elif key in SOLD_SLOTS:
			item = item_id(key, value)
			if item not in FREE and item not in owned:
				return None
			clean[key] = value
		elif key in FREE_CHOICES:
			# JSON from the game may carry 1.0 for 1, and Python thinks True == 1
			if isinstance(value, float):
				value = int(value)
			if not any(value == c and type(value) is type(c) for c in FREE_CHOICES[key]):
				return None
			clean[key] = value
	return clean
