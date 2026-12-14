"""Membre 3 : récupération, nettoyage et organisation des offres d'emploi.

    python ai/job_collector.py                 # récupère, nettoie, met à jour data/jobs.csv
    python ai/job_collector.py --dry-run       # affiche le résultat sans écrire
    python ai/job_collector.py --sources remotive arbeitnow
    python ai/job_collector.py --keep-no-skills

Sources (API publiques, sans clé) :
  - remotive   : https://remotive.com/api/remote-jobs
  - arbeitnow  : https://www.arbeitnow.com/api/job-board-api
Les offres de démonstration (source *_demo) déjà présentes dans data/jobs.csv sont conservées.

Le CSV produit a les colonnes attendues par backend/app/services/job_importer.py ;
`python -m app.seed` (ou Docker) l'importe dans PostgreSQL.
"""
import argparse
import csv
import re
import sys
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import requests

from cv_parser import SKILLS, find_terms, normalize

COLUMNS = ["source", "job_id", "title", "company", "location",
           "contract_type", "salary", "description", "skills", "url"]
DEFAULT_CSV = Path(__file__).resolve().parents[1] / "data" / "jobs.csv"
MAX_DESCRIPTION = 1500          # caractères gardés (le matching et la lettre n'ont pas besoin de plus)
TIMEOUT = 20
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
}


# ---------- Nettoyage ----------
class _TextExtractor(HTMLParser):
    """HTML -> texte brut, en gardant les retours à la ligne des blocs."""
    BLOCKS = {"p", "br", "li", "div", "h1", "h2", "h3", "h4", "tr", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    parser = _TextExtractor()
    parser.feed(raw or "")
    return unescape("".join(parser.parts))


def clean_text(raw: str, limit: int = MAX_DESCRIPTION) -> str:
    """Retire HTML, espaces multiples et caractères invisibles ; coupe proprement."""
    text = html_to_text(raw).replace("\xa0", " ").replace("\u200b", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        end = max(cut.rfind(". "), cut.rfind("; "))
        text = (cut[:end + 1] if end > limit * 0.6 else cut.rsplit(" ", 1)[0]) + "…"
    return text


def clean_line(value) -> str:
    return re.sub(r"\s+", " ", html_to_text(str(value or ""))).strip()


CONTRACTS = {
    "full time": "Temps plein", "full-time": "Temps plein", "full_time": "Temps plein",
    "part time": "Temps partiel", "part-time": "Temps partiel", "part_time": "Temps partiel",
    "contract": "Contrat", "freelance": "Freelance",
    "internship": "Stage", "intern": "Stage", "stage": "Stage", "praktikum": "Stage",
    "vollzeit": "Temps plein", "teilzeit": "Temps partiel",
    "cdi": "CDI", "cdd": "CDD",
}


def normalize_contract(value) -> str:
    """Valeurs courantes -> libellés français. On ne devine rien : inconnu = vide."""
    if isinstance(value, list):
        value = value[0] if value else ""
    key = clean_line(value).lower()
    return CONTRACTS.get(key, "")


def clean_job(job: dict) -> dict | None:
    """Une offre propre, ou None si elle est inutilisable (pas de titre/entreprise)."""
    title, company = clean_line(job.get("title")), clean_line(job.get("company"))
    if not title or not company:
        return None
    description = clean_text(job.get("description"))   # version courte, stockée
    full_text = clean_text(job.get("description"), limit=50_000)
    skills = find_terms(f"{title} {full_text}", SKILLS)
    return {
        "source": clean_line(job.get("source")) or "inconnue",
        "job_id": clean_line(job.get("job_id")),
        "title": title,
        "company": company,
        "location": clean_line(job.get("location")),
        "contract_type": normalize_contract(job.get("contract_type")),
        "salary": clean_line(job.get("salary")),
        "description": description,
        "skills": ", ".join(skills),
        "url": clean_line(job.get("url")),
    }


def dedupe(jobs: list) -> list:
    """Même titre + entreprise + lieu = même offre (publiée sur plusieurs sources)."""
    seen, unique = set(), []
    for job in jobs:
        key = (normalize(job["title"]), normalize(job["company"]), normalize(job["location"]))
        if key not in seen:
            seen.add(key)
            unique.append(job)
    return unique


# ---------- Sources ----------
def _get_json(url: str, params: dict | None = None):
    r = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def fetch_remotive(limit: int = 60) -> list:
    data = _get_json("https://remotive.com/api/remote-jobs",
                     {"category": "software-dev", "limit": limit})
    return [{
        "source": "remotive", "job_id": j.get("id"), "title": j.get("title"),
        "company": j.get("company_name"),
        "location": j.get("candidate_required_location") or "Remote",
        "contract_type": j.get("job_type"), "salary": j.get("salary"),
        "description": j.get("description"), "url": j.get("url"),
    } for j in data.get("jobs", [])]


def fetch_arbeitnow(limit: int = 60) -> list:
    data = _get_json("https://www.arbeitnow.com/api/job-board-api")
    return [{
        "source": "arbeitnow", "job_id": j.get("slug"), "title": j.get("title"),
        "company": j.get("company_name"),
        "location": j.get("location") or ("Remote" if j.get("remote") else ""),
        "contract_type": j.get("job_types"), "salary": "",
        "description": j.get("description"), "url": j.get("url"),
    } for j in data.get("data", [])[:limit]]


SOURCES = {"remotive": fetch_remotive, "arbeitnow": fetch_arbeitnow}


def collect(sources=None, keep_no_skills: bool = False) -> tuple:
    """Retourne (offres propres, rapport). Une source en panne n'arrête pas les autres."""
    report = {}
    cleaned = []
    for name in sources or SOURCES:
        try:
            raw = SOURCES[name]()
        except (requests.RequestException, ValueError) as e:
            report[name] = {"erreur": str(e)[:120]}
            continue
        jobs = [j for j in (clean_job(r) for r in raw) if j]
        no_skills = sum(1 for j in jobs if not j["skills"])
        if not keep_no_skills:   # le dictionnaire SKILLS est informatique : sans compétence = hors sujet
            jobs = [j for j in jobs if len(j["skills"].split(", ")) >= 2]
        report[name] = {"recues": len(raw), "gardees": len(jobs), "sans_competence": no_skills}
        cleaned += jobs
    return dedupe(cleaned), report


# ---------- CSV ----------
def read_csv(path: Path) -> list:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, jobs: list) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(jobs)


def merge(existing: list, new: list, fetched_sources: set) -> list:
    """Garde les offres existantes (démo comprises), remplace celles des sources rafraîchies."""
    kept = [j for j in existing if j.get("source") not in fetched_sources]
    return dedupe(kept + new)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--sources", nargs="+", choices=list(SOURCES), default=list(SOURCES))
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--keep-no-skills", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    jobs, report = collect(args.sources, args.keep_no_skills)
    for name, info in report.items():
        print(f"{name:10s} {info}")
    if not jobs:
        sys.exit("Aucune offre récupérée (internet ? source en panne ?). data/jobs.csv n'a pas été modifié.")

    merged = merge(read_csv(args.csv), jobs, {j["source"] for j in jobs})
    print(f"{len(jobs)} nouvelles offres, {len(merged)} au total dans {args.csv.name}")
    if args.dry_run:
        for j in jobs[:5]:
            print(f"  - {j['title']} | {j['company']} | {j['skills']}")
    else:
        write_csv(args.csv, merged)
        print("Écrit. Pour l'importer : python -m app.seed (dossier backend) ou relancer Docker.")


if __name__ == "__main__":
    main()
