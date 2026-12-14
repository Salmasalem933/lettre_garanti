"""Membre 3 : test de la qualité des lettres générées.

    python ai/evaluate_letters.py uploads/cv01.pdf uploads/cv02.pdf [--top 3] [--no-llm]

Pour chaque CV, génère une lettre pour ses `--top` meilleures offres, applique les contrôles
automatiques (compétences inventées, chiffres inventés, longueur, langue, entreprise citée...)
et écrit uploads/eval/lettres_evaluation.csv avec des colonnes vides (note de 1 à 5 :
pertinence, fidélité, ton, clarté) à remplir À LA MAIN : les contrôles automatiques ne
remplacent pas la relecture humaine.
"""
import argparse
import csv
import sys
from pathlib import Path

from cv_parser import read_cv
from letter_generator import call_llm, generate_letter, no_llm
from matching import load_jobs_csv, rank_jobs

OUT = Path(__file__).resolve().parents[1] / "uploads" / "eval" / "lettres_evaluation.csv"
MANUAL = ["note_pertinence", "note_fidelite", "note_ton", "note_clarte", "commentaire"]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("cvs", nargs="+")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()

    jobs, rows = load_jobs_csv(), []
    for cv_path in args.cvs:
        cv_text = read_cv(cv_path)
        for r in rank_jobs(cv_text, jobs)[:args.top]:
            res = generate_letter(cv_text, r["job"], r["explanation"],
                                  llm=no_llm if args.no_llm else call_llm)
            rows.append({
                "cv": Path(cv_path).name, "offre": f"{r['job'].get('job_id')} {r['job']['title']}",
                "score_matching": r["score"], "source": res["source"],
                "nb_mots": len(res["letter"].split()),
                "avertissements": " | ".join(res["warnings"]), "lettre": res["letter"],
                **{c: "" for c in MANUAL}})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:   # utf-8-sig : s'ouvre bien dans Excel
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    clean = sum(1 for r in rows if not r["avertissements"])
    print(f"{len(rows)} lettres, {clean} sans avertissement ({clean / len(rows):.0%}).")
    print(f"Remplis les colonnes de notes dans {OUT}")


if __name__ == "__main__":
    main()
