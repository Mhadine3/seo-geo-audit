"""Motifs FR/EN des signaux commerciaux. Règles fixes et lisibles : à compléter ici."""

from __future__ import annotations

import re

_I = re.IGNORECASE

_NOMBRE = r"\d{1,3}(?:[ .,\u00a0\u202f]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_PAS_UN_PRIX = r"(?!\d|[.,]\d|\s?(?:k|m|md|bn?|millions?|milliards?|billions?)\b)"  # 5 M€, $2bn
PRIX = re.compile(
    rf"(?<![\w.,$])(?:[$£€][\s  ]?(?:{_NOMBRE}){_PAS_UN_PRIX}"  # € 3,00 ou €3,00
    rf"|(?:{_NOMBRE})[\s  ]?"  # 3,00 € ou 4.50EUR
    rf"(?:€(?:\d{{2}}\b)?|£|\$(?!\w)|(?:euros?|eur|usd|gbp|chf|mad|dhs?)\b))",
    _I,
)

# Action d'achat : libellé d'un bouton ou d'un lien (« Ajouter au panier », « Acheter »).
ACHAT = re.compile(
    r"ajoute[rz]? au panier|achete[rz]|achète|add to (?:cart|bag|basket)|buy (?:now|it now)", _I
)

AVIS = re.compile(
    r"\b\d[\d\s.,]*\s?(?:avis|reviews?|ratings?|évaluations?)\b"
    r"|\bavis (?:clients?|vérifiés?|google|trustpilot)\b"
    r"|\b(?:customer|verified|google|trustpilot) reviews?\b"
    r"|\btémoignages? (?:de )?(?:nos )?clients?\b|\bcustomer testimonials?\b"
    r"|(?<![\d/.,])[0-5](?:[.,]\d{1,2})?\s?(?:/\s?5|sur 5|out of 5)\b(?!\s?/)"
    r"|[★⭐]{3,}|[★⭐]\s?\d[.,]\d|\d[.,]\d\s?[★⭐]",
    _I,
)

LIVRAISON = re.compile(
    r"\blivraisons?\b(?! continue)|\blivrée?s? (?:en|sous|chez|à|gratuitement|dans)\b"
    r"|\bexpédi(?:é|ée|és|ées|tion|tions)\b|\bfrais de port\b"
    r"|\b(?:free|standard|express|fast|next[- ]day|home|worldwide) (?:shipping|delivery)\b"
    r"|\b(?:shipping|delivery) (?:costs?|fees?|times?|polic(?:y|ies)|info(?:rmation)?|options?)\b"
    r"|\bshipping (?:&|and) (?:returns?|delivery)\b|\bships (?:within|in) \d",
    _I,
)

RETOURS = re.compile(
    r"\bretours? (?:gratuits?|offerts?|faciles?|possibles?|acceptés?|sous|et échanges?|& échanges?)\b"
    r"|\b(?:livraisons?|échanges?) (?:et|&|/) retours?\b|\b(?:politique|frais|délai) de retours?\b"
    r"|\bsatisfaite?s? ou remboursée?s?\b|\b(?:droit|délai) de rétractation\b"
    r"|\bjours pour (?:changer d['’]avis|(?:nous )?(?:le |la |les )?retourner)\b"
    r"|\b(?:free|easy|\d+[- ]day) returns?\b|\breturns? polic(?:y|ies)\b"
    r"|\b(?:shipping|delivery|exchanges?) (?:&|and) returns?\b|\bmoney[- ]back guarantee\b",
    _I,
)

# Appliqué au libellé d'un bouton ou d'un lien : il doit commencer par une action.
APPEL_ACTION = re.compile(
    r"(?:"
    r"(?:j['’]|je (?:m['’])?)?(?:ajoute[rz]?|achète|achete[rz]|commande[rz]?|réserve[rz]?|profite[rz]?"
    r"|essaye[rz]?|essaie|teste[rz]?|commence[rz]?|démarre[rz]?|télécharge[rz]?|installe[rz]?|découvre|découvr(?:ir|ez)"
    r"|demande[rz]?|obten(?:ir|ez)|recev(?:oir|ez)|contacte[rz]?|appele[rz]|inscris|rejoign(?:ez|s)|rejoindre)"
    r"|s['’](?:inscrire|abonner)|(?:inscrivez|abonnez)-vous|nous contacter|voir l['’]offre"
    r"|pren(?:dre|ez|ds) (?:un )?rendez-vous|en savoir plus"
    r"|add to (?:cart|bag|basket)|buy|shop now|order|book|get|start|try|sign up|subscribe|request"
    r"|schedule|contact(?: us)?|download|install|join|discover|learn more|talk to"
    r")\b",
    _I,
)
APPEL_ACTION_MOTS_MAX = 6  # au-delà, c'est un titre ou une phrase, pas un bouton
