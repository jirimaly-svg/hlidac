"""Rozhodne, zda smí workflow stabilni.yml posunout větev stabilni na commit.

Čte řádky „jméno<TAB>status<TAB>conclusion“ (check-runs commitu) ze stdin. Posun jen když:
- jsou přítomné povinné kontroly (testy a instalace na Ubuntu) - chybějící = ještě ve frontě,
- všechny kontroly jsou dokončené a zelené (success / skipped / neutral).
Kód 0 = posunout, 1 = nechat. Volitelné kontroly (firmware) blokují jen když běží nebo selžou."""
import sys

REQUIRED = (("test", "testy"), ("instalace", "instalace na Ubuntu"))
OK = {"success", "skipped", "neutral"}


def decide(lines: list[str]) -> tuple[bool, str]:
    runs = []
    for line in lines:
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= 3 and parts[0] and parts[0] != "posun":
            runs.append(parts[:3])
    for prefix, label in REQUIRED:
        if not any(n == prefix or n.startswith(prefix + " (") for n, _, _ in runs):
            return False, f"chybí kontrola „{label}“ (možná ještě čeká ve frontě)"
    for name, status, conclusion in runs:
        if status != "completed":
            return False, f"„{name}“ ještě běží"
        if conclusion not in OK:
            return False, f"„{name}“ skončila: {conclusion}"
    return True, f"všech {len(runs)} kontrol prošlo"


if __name__ == "__main__":
    ok, why = decide(sys.stdin.readlines())
    print(("posun: " if ok else "stabilni zůstává: ") + why)
    sys.exit(0 if ok else 1)
