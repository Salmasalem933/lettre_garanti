"""Branche le module IA sur le backend (uvicorn doit tourner).

    python ai/api_client.py ton_email@example.com
"""
import getpass
import sys

import requests

from cv_parser import parse_cv
from letter_generator import generate_letter
from matching import rank_jobs
from verification import check_cv

API = "http://127.0.0.1:8000"


def main(email: str) -> None:
    password = getpass.getpass("Mot de passe : ")
    s = requests.Session()
    login = s.post(f"{API}/auth/login", json={"email": email, "password": password}, timeout=30)
    login.raise_for_status()
    s.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

    def call(method, url, **kwargs):
        r = s.request(method, API + url, timeout=30, **kwargs)
        if not r.ok:
            sys.exit(f"Erreur {r.status_code} sur {url} : {r.text}")
        return r.json()

    # 1) Texte du CV le plus récent
    cvs = call("GET", "/cvs/")
    if not cvs:
        sys.exit("Aucun CV : envoie-le d'abord avec POST /cvs/upload dans /docs")
    cv = call("GET", f"/cvs/{cvs[0]['id']}")

    check = check_cv(cv["extracted_text"])
    if check["raisons"]:
        print(f"Attention, CV {check['niveau']} : {'; '.join(check['raisons'])}")
        if input("Continuer quand même ? (o/n) : ").strip().lower() != "o":
            return

    # 2) Profil : PUT s'il existe, sinon POST
    profile = parse_cv(cv["extracted_text"])
    exists = s.get(f"{API}/profiles/me", timeout=30).status_code == 200
    call("PUT" if exists else "POST", "/profiles/me" if exists else "/profiles/", json=profile)
    print("Profil enregistré :", ", ".join(profile["competences"]) or "aucune compétence")

    # 3) Matching
    ranking = rank_jobs(cv["extracted_text"], call("GET", "/jobs/", params={"limit": 100}))[:5]
    for i, r in enumerate(ranking, 1):
        print(f"{i}. {r['score']:5.1f}  {r['job']['title']} - {r['job']['company']}")

    # 4) Seulement l'offre choisie : chaque candidature consomme le quota de la formule
    choice = input("Numéro de l'offre à enregistrer (Entrée = aucune) : ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(ranking):
        r = ranking[int(choice) - 1]
        # 5) Lettre personnalisée (LLM, ou lettre modèle si pas de clé API)
        name = call("GET", "/auth/me").get("nom")
        letter = generate_letter(cv["extracted_text"], r["job"], r["explanation"], name)
        print(f"\n{letter['letter']}\n--- source : {letter['source']} ---")
        for w in letter["warnings"]:
            print("Attention :", w)
        call("POST", "/applications/", json={
            "job_id": r["job"]["id"], "cv_id": cv["id"],
            "score": r["score"], "match_explanation": r["explanation"],
            "cover_letter": letter["letter"],
        })
        print("Candidature créée (statut : à envoyer). La lettre doit être relue puis validée "
              "(POST /applications/{id}/validate) avant l'envoi.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage : python ai/api_client.py ton_email")
    main(sys.argv[1])
