"""Build the small checked-in F1 index from the workspace's exported tables."""
import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEEP = {"Weapon", "Ability", "PassiveAbility", "UltimateAbility"}


def read(path):
    return Path(path).read_text(encoding="utf-8-sig")


def build_index(folder):
    table = json.loads(read(folder / "hero-keywords.json"))
    f1 = json.loads(read(folder / "hero-f1.json"))
    roster = json.loads(read(HERE / "hero_tags.json"))["heroes"]
    if table["build"] != f1["build"] or set(f1["heroes"]) != set(roster):
        raise ValueError("F1 build or hero roster mismatch")
    result = {"build": table["build"], "locale": table["locale"], "table": table["table"],
              "keywords": {}, "heroes": {}}
    for name, hero in roster.items():
        guid = hero["config_guid"]
        source = table["heroes"][guid]
        rows = result["heroes"][guid] = []
        if source["Name"] != name:
            raise ValueError(f"Wrong hero GUID for {name}")
        for item, detail in zip(source["Loadouts"], f1["heroes"][name], strict=True):
            if item["Category"] not in KEEP:
                continue
            if any(detail[field] != value for field, value in item.items()):
                raise ValueError(f"Inconsistent F1 tags for {name} / {item['GUID']}")
            keys = [key for key in item["KeywordIDs"] if key]
            labels = [table["dictionary"][key]["name"] for key in keys]
            if labels != item["Keywords"] or labels != [f1["dictionary"][key]["name"] for key in keys]:
                raise ValueError(f"Inconsistent F1 dictionary for {name} / {item['GUID']}")
            result["keywords"].update(zip(keys, labels))
            rows.append({"name": item["Name"], "id": item["GUID"], "kind": item["Category"], "keys": keys})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Folder containing hero-f1.json and hero-keywords.json")
    index = build_index(parser.parse_args().folder)
    dest = HERE / "f1_tags.json"
    dest.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Build {index['build']} · {len(index['heroes'])} heroes · {len(index['keywords'])} keyword IDs")
