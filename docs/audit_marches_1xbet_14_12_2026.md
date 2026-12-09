# Audit des paris 1xBet servis par API-Football (14/12/2026)

Source : sonde `sonde-odds-complets` sur Arsenal – Real Madrid (fixture 1635610), sans aucun filtre. 1xBet (bookmaker 11) renvoie **toujours 40 types de paris** (même liste sur Championship et Ligue des champions).
Captures de l'application 1xBet du même match (09/12/2026) : voir la conversation.

## Les 40 types servis et leur état dans le pipeline

| id | Type de paris (nom API) | État |
|---|---|---|
| 1 | Match Winner | utilisé (Full Time Result) |
| 4 | Asian Handicap (34 valeurs) | utilisé |
| 5 | Goals Over/Under (42) | utilisé |
| 8 | Both Teams Score | utilisé |
| 12 | Double Chance | utilisé |
| 16 / 17 | Total - Home / Total - Away | utilisé |
| 21 | Odd/Even (buts du match) | utilisé |
| 45 | Corners Over Under (50) | utilisé |
| 56 | Corners Asian Handicap | utilisé depuis le 14/12 (« Handicap Corners ») |
| 57 / 58 | Home / Away Corners Over/Under | utilisé |
| 80 | Cards Over/Under (3,5 et 4,5) | utilisé depuis le 14/12 comme « Total Cartons (tous) » (onglet « Cards » de 1xBet, distinct de « Yellow Cards ») |
| 23 / 60 | Home / Away Odd/Even | **branché le 14/12** (« Pair/Impair Équipe 1/2 ») |
| 338 | Corners. Odd/Even | **branché le 14/12** (« Pair/Impair Corners ») |
| 55 | Corners 1x2 | **branché le 14/12** (« Corners 1X2 », Poisson sur les corners par équipe) |
| 339 | Corners. Double Chance | **branché le 14/12** (« Corners Double Chance ») |
| 3, 13 | Second Half Winner, First Half Winner | ignoré : demande un modèle de mi-temps que le projet n'a pas |
| 6, 26 | Goals Over/Under 1re / 2e mi-temps | ignoré (mi-temps) |
| 19, 104 | Asian Handicap 1re / 2e mi-temps | ignoré (mi-temps) |
| 20, 33 | Double Chance 1re / 2e mi-temps | ignoré (mi-temps) |
| 34, 35 | BTTS 1re / 2e mi-temps | ignoré (mi-temps) |
| 22, 63 | Odd/Even 1re / 2e mi-temps | ignoré (mi-temps) |
| 105 à 108 | Team Total Goals 1re / 2e mi-temps (domicile, extérieur) | ignoré (mi-temps) |
| 77 | Total Corners (1st Half) | ignoré (mi-temps) |
| 7 | HT/FT Double | ignoré (mi-temps, cotes longues) |
| 11 | Highest Scoring Half | ignoré (mi-temps) |
| 10 | Exact Score (121 valeurs) | ignoré (probabilités très faibles, inutilisables dans un coupon) |
| 31, 62 | Correct Score 1re / 2e mi-temps | ignoré (mi-temps) |

Bilan : 13 types déjà utilisés + 5 branchés ce jour = 18 ; 22 types ignorés (mi-temps ou scores exacts).

## Ce que 1xBet propose sur son site mais que le flux ne transmet pas
Fautes (Total, Total 1, Total 2, Handicap), hors-jeux (idem), tirs cadrés (Total, Total 1, Total 2), cartons jaunes « Yellow Cards » (Total 1,5 à 6,5, Total 1, Total 2, Handicap), « Both Teams To Get Cards ».
Avant le 24-25/10/2026 le flux en contenait une partie (fautes, hors-jeux, tirs cadrés, tirs, « Yellow Over/Under ») ; ce n'est plus le cas. Vérifié par appel direct à l'API, sans passer par le pipeline :
pagination (une seule page), paramètre `bet=` par type (rien), 24 autres bookmakers connus de l'API (aucune cote pour ce match).

## Complément Bet365 (même API, même clé)
Bet365 sert encore : Total Shots, Total ShotOnGoal, Offsides Total / Home Total / Away Total, Cards Over/Under + handicaps, Home/Away Team Total Cards, Player Fouls Committed (fautes de JOUEURS seulement, pas de total d'équipe).
Le pipeline utilise désormais Bet365 pour tirs, tirs cadrés, hors-jeux et fautes quand 1xBet ne les transmet pas ; le marché porte « [Bet365] » dans son nom (visible sur le ticket) : la cote 1xBet peut différer, à vérifier avant de parier.
**Désactivé par défaut depuis le 14/12/2026** (demande du propriétaire : seules les cotes 1xBet sont utilisées). Réactivable : `SUPPLEMENT_BET365=1`. Coût si actif : 1 appel API-Football de plus par match.
Non repris (sens incertain) : Home/Away Team Total Cards (cartons de l'équipe : jaunes seuls ou jaunes + rouges ?).
