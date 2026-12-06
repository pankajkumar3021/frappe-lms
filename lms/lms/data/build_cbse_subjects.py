"""Generate cbse_subjects.json from the CBSE master syllabus.

Run from a checkout that has gradex-content next to it:
  python3 lms/lms/data/build_cbse_subjects.py ~/projects/gradex-content/cbse/cbse_syllabus_2026-27.yml

Each programme ("Class 6" ... "Class 12") lists the subjects of its class in the master file.
"""

import json
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
LABELS = {
	"mathematics": "Mathematics",
	"english": "English",
	"science": "Science",
	"social_science": "Social Science",
	"physics": "Physics",
	"chemistry": "Chemistry",
	"biology": "Biology",
}


def main(path):
	data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["cbse_syllabus_2026-27"]
	programmes = {}
	for key, subjects in data.items():
		if not key.startswith("class_"):
			continue
		name = f"Class {key.split('_')[1]}"
		programmes[name] = [{"key": k, "label": LABELS[k]} for k in subjects]
	# The Class 11 and 12 entries are the Science stream, so each class lists its own.
	out = {"source": "cbse/cbse_syllabus_2026-27.yml", "programmes": programmes}
	(HERE / "cbse_subjects.json").write_text(
		json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
	)
	for name, subs in programmes.items():
		print(name, [s["label"] for s in subs])


if __name__ == "__main__":
	main(sys.argv[1])
