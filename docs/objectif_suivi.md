# Objectif suivi (défini le 17/12/2026)

Mesures sur les **30 derniers jours**, coupons réellement **envoyés** et entièrement **jugés**. Commande : `python -m app.taches objectif` (depuis `backend/`). Le même texte est donné à l'IA à chaque run avec la mémoire d'apprentissage.

| # | Mesure | Cible | Point de départ (17/12/2026) |
|---|---|---|---|
| 1 (principal) | Retour par unité misée = somme des cotes des coupons gagnés / nombre de coupons | **≥ 1,00 pour chaque profil** (1,00 = mise rendue) | Prudent 0,95 · Équilibré 0,61 · Gainer 4,11 (quelques très grosses cotes gagnées : peu fiable) |
| 2 | Taux de gain des coupons | Prudent ≥ 35 % · Équilibré ≥ 20 % · Gainer ≥ 12 % | 18,9 % (7/37) · 5,3 % (2/38) · 16,1 % (5/31) |
| 3 | Honnêteté des probabilités : annoncé − réel sur les jambes | **≤ 3 points** | environ +2,3 points (72,7 % annoncés, 70,4 % réels), mais jusqu'à +20 points par catégorie |

Une mesure n'est jugée qu'à partir de 15 coupons par profil (100 jambes pour la mesure 3) ; avant, elle est « en cours de mesure ». À relire chaque semaine.

## Leviers mis en place le 17/12/2026
- Bandes de cote plus basses (2-4 / 4,5-7 / 7,5-12) et 2 à 6 jambes par coupon.
- Paris où le modèle dépasse le marché de 20 points ou plus écartés du catalogue (réel 59,8 % pour 71,7 % annoncés).
- Calibration par catégorie : la probabilité est baissée du biais mesuré de sa catégorie (Tirs −15, Corners équipe 1 −11, Handicap −8, …), jamais relevée . **Désactivée le 25/12/2026** : biais mesurés sur les seules jambes choisies, démentis sur tous les paris candidats (69 matchs : écart +1,3 point sans calibration, +8,3 avec).
- Mémoire de 60 jours (fiabilité par catégorie, cote, edge, taille de coupon) relue à chaque run.

## Règle de décision
Si après 30 jours et au moins 15 coupons par profil la mesure 1 reste sous 1,00 pour un profil, on baisse encore la bande de ce profil ou on le retire ; si la mesure 3 dépasse 3 points, on recalcule les biais par catégorie.
