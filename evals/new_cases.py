"""Ten own test claims for the 2027 change request. The expected answers were worked out by hand
from the brief and the policy wording, not by running the engine. The working is in `why`."""
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

PEOPLE = {  # policy: (name, age, sex, date of birth, plan on the card)
    "STH2400074": ("Geeta Menon", 52, "F", "1974-03-09", "Starr Smart Health"),
    "STH2400222": ("Lalitha Bhatt", 38, "F", None, "Starr Family Floater"),
    "STH2401221": ("Naveen Iyer", 56, "M", None, "Starr Family Floater"),
    "STH2400962": ("Geeta Saxena", 71, "F", None, "Starr Senior Care"),
    "STH2400814": ("Lalitha Joshi", 68, "F", None, "Starr Senior Care"),
    "STH2400407": ("Sunita Pillai", 66, "F", None, "Starr Smart Health"),
    "STH2401665": ("Mohan Das", 63, "M", None, "Starr Senior Care"),
    "STH2401998": ("Lalitha Saxena", 46, "F", None, "Starr Smart Health"),
    "STH2400555": ("Arvind Chauhan", 63, "M", None, "Starr Senior Care"),
    "STH2401369": ("Naveen Menon", 57, "M", None, "Starr Family Floater"),
}


def case(id, group, policy, network, dates, diagnosis, procedure, daycare, room, items, expect, why, printed_total=None):
    decision, payable, kind, flags = expect
    return dict(claim_id=id, group=group, policy_number=policy, network=network, admission_date=dates[0], discharge_date=dates[1],
                diagnosis=diagnosis, procedure=procedure, daycare=daycare, room=room, items=items, decision=decision,
                payable_amount=payable, claim_type=kind, fraud_flags=flags, why=why, printed_total=printed_total,
                total_billed=sum(a for _, a in items), patient_name=PEOPLE[policy][0])


CASES = [
    case("NEW01", "day-care", "STH2400074", True, ("2027-01-06", "2027-01-06"), "Chronic kidney disease", "Haemodialysis", False, (8000, 1),
         [("Room rent", 8000), ("Nursing charges", 1500), ("Doctor visit charges", 2000), ("Pharmacy", 4000), ("Consumables", 6500), ("Gloves", 300)],
         ("approve", 22000, "daycare", []), "Same date, so day-care. No room cap. 22,300 less gloves 300."),
    case("NEW02", "day-care", "STH2400222", True, ("2027-01-10", "2027-01-11"), "Breast cancer", "Chemotherapy", True, (7000, 1),
         [("Room rent", 7000), ("Nursing charges", 1200), ("Doctor visit charges", 3000), ("Pharmacy", 42000), ("Toiletries", 400)],
         ("approve", 53200, "daycare", []), "Summary says day care. Room is over 6,000 but not capped. 53,600 less 400."),
    case("NEW03", "non-network", "STH2401221", False, ("2027-01-04", "2027-01-08"), "Dengue fever", "Medical management", False, (5000, 4),
         [("Room rent", 20000), ("Nursing charges", 3200), ("Doctor visit charges", 4800), ("Pharmacy", 9000), ("Diagnostics", 3000)],
         ("partial", 34000, "inpatient", []), "40,000 less 15%."),
    case("NEW04", "non-network", "STH2400962", False, ("2027-01-12", "2027-01-17"), "Pneumonia", "Medical management", False, (4500, 5),
         [("Room rent", 22500), ("Nursing charges", 4000), ("Doctor visit charges", 6000), ("Pharmacy", 12000), ("Diagnostics", 5500)],
         ("partial", 35000, "inpatient", []), "The example in the brief: 50,000, 20% + 15% capped at 30%."),
    case("NEW05", "both", "STH2400814", False, ("2027-01-05", "2027-01-05"), "Cataract", "Phacoemulsification with IOL", True, (9000, 1),
         [("Room rent", 9000), ("Surgeon fees", 25000), ("OT charges", 12000), ("Implants", 20000), ("Pharmacy", 2000)],
         ("partial", 21000, "daycare", []), "Cataract limit 30,000, then 30% capped co-pay."),
    case("NEW06", "both", "STH2400407", False, ("2027-01-08", "2027-01-09"), "Kidney stones", "Lithotripsy", True, (6000, 1),
         [("Room rent", 6000), ("Surgeon fees", 30000), ("OT charges", 10000), ("Pharmacy", 3500), ("Admission kit", 500)],
         ("partial", 37125, "daycare", []), "50,000 less 500 = 49,500, less 10% + 15%."),
    case("NEW07", "before cut-off", "STH2401665", False, ("2026-12-31", "2027-01-03"), "Typhoid fever", "Medical management", False, (4000, 3),
         [("Room rent", 12000), ("Nursing charges", 2400), ("Doctor visit charges", 3600), ("Pharmacy", 8000), ("Diagnostics", 4000)],
         ("partial", 24000, "inpatient", []), "Admitted 31 Dec 2026: old rules, so only the 20% co-pay."),
    case("NEW08", "before cut-off", "STH2401998", True, ("2026-12-31", "2026-12-31"), "Chronic kidney disease", "Haemodialysis", True, (8000, 1),
         [("Room rent", 8000), ("Nursing charges", 1600), ("Doctor visit charges", 2400), ("Pharmacy", 3000)],
         ("partial", 10500, "inpatient", []), "Old rules: room 5,000, then 1,600 and 2,400 at 62.5%, plus 3,000."),
    case("NEW09", "day-care", "STH2400555", True, ("2027-01-07", "2027-01-07"), "Cataract", "Phacoemulsification with IOL", True, (4000, 1),
         [("Room rent", 4000), ("Surgeon fees", 20000), ("Implants", 15000), ("Pharmacy", 1000)],
         ("reject", 0, "daycare", []), "Policy began 16 Feb 2026. The 24-month wait still applies to day-care."),
    case("NEW10", "day-care", "STH2401369", True, ("2027-01-09", "2027-01-09"), "Gastritis", "Diagnostic endoscopy", True, (3000, 1),
         [("Room rent", 3000), ("Doctor visit charges", 4000), ("Diagnostics", 12000), ("Consumables", 2000)],
         ("query", 21000, "daycare", ["total_mismatch"]), "Planted: the printed total is 26,000 but the lines add up to 21,000.", 26000),
]


def font(size, bold=False, hand=False):
    folder = Path("/usr/share/fonts/truetype/dejavu")
    return ImageFont.truetype(str(folder / f"DejaVuSans{'-Bold' if bold else ''}.ttf"), size)


def sheet(rows, dice, photo):
    """Draw text rows on paper, then make it look scanned: tilt, specks, blur, and a table edge for photos."""
    page = Image.new("RGB", (1654, 2339), (253, 253, 252))
    pen, y = ImageDraw.Draw(page), 90
    for row in rows:
        if row is None:
            pen.line((110, y + 6, 1500, y + 6), fill=(40, 40, 40), width=3)
            y += 22
            continue
        left, right, size, bold = row
        pen.text((110, y), left, font=font(size, bold), fill=(25, 25, 25))
        if right:
            wide = pen.textlength(right, font(size))
            pen.text((1400 - wide if bold is None else 430, y), right, font=font(size), fill=(25, 25, 25))
        y += int(size * 1.75)
    for _ in range(2500):
        x, z = dice.randrange(1654), dice.randrange(2339)
        shade = dice.randrange(150, 235)
        page.putpixel((x, z), (shade, shade, shade))
    page = page.rotate(dice.uniform(-1.8, 1.8), Image.BICUBIC, fillcolor=(240, 240, 238)).filter(ImageFilter.GaussianBlur(0.7))
    if photo:
        table = Image.new("RGB", (1854, 2539), tuple(dice.randrange(60, 130) for _ in range(3)))
        table.paste(page, (100, 100))
        page = table.resize((1390, 1904), Image.LANCZOS)
    return page


def build(folder: Path) -> dict[str, list[str]]:
    """Write every document and return {claim_id: [file names]}."""
    files = {}
    for number, c in enumerate(CASES):
        dice = random.Random(number)
        name, age, sex, dob, plan = PEOPLE[c["policy_number"]]
        hospital = ["Riverside General Hospital", "Green Park Hospital"][number % 2]
        rate, days = c["room"]
        heading = [(hospital, "", 40, True), ("Chennai", "", 22, False), ("", "", 14, False)]
        pair = lambda label, value: (label, value, 26, True)
        bill = heading + [("FINAL BILL / INVOICE", "", 32, True), pair("Bill No:", f"NEW/2027/{70000 + number * 37}"), pair("Bill Date:", c["discharge_date"]),
                pair("Patient:", name), pair("Age / Sex:", f"{age} / {sex}"), pair("Policy No:", c["policy_number"]),
                pair("Admitted:", c["admission_date"]), pair("Discharged:", c["discharge_date"]),
                pair("Room:", f"Single room @ Rs {rate:,}/day x {days}"), None, ("Particulars", "Amount (Rs)", 26, None)]
        bill += [(item, f"{amount:,}.00", 26, None) for item, amount in c["items"]]
        bill += [None, ("TOTAL", f"{c['printed_total'] or c['total_billed']:,}.00", 28, None)]
        words = "Day care procedure. " if c["daycare"] else ""
        summary = heading + [("DISCHARGE SUMMARY", "", 32, True), pair("Name:", name), pair("Age:", f"{age} years"), pair("Sex:", sex),
                pair("Date of admission:", "      " + c["admission_date"]), pair("Date of discharge:", "      " + c["discharge_date"]),
                pair("Diagnosis:", c["diagnosis"]), pair("Procedure:", c["procedure"]), ("", "", 14, False), ("Course in hospital:", "", 26, True),
                (f"{words}{c['procedure']} done. Recovery uneventful.", "", 26, False), ("Discharged in stable condition. Review after 7 days.", "", 26, False)]
        out = folder / c["claim_id"]
        out.mkdir(parents=True, exist_ok=True)
        sheet(bill, dice, False).save(out / "scan_01.pdf", resolution=200)
        sheet(summary, dice, True).save(out / "IMG_0002.jpg", quality=82)
        files[c["claim_id"]] = ["scan_01.pdf", "IMG_0002.jpg"]
    return files


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1])))
