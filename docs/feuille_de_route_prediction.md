# Feuille de route : prédiction fiable, durable, rentable (17/12/2026)

## Constat chiffré (jambes envoyées et jugées, dédoublonnées, ~1 900 jambes)
- **Aucun avantage démontré sur le marché.** Retour d'une jambe jouée seule (cote × réussite − 1) : cotes < 1,30 : −4,4 % ; 1,30-1,45 : −0,9 % ; 1,45-1,60 : −6,2 % ; 1,60-2,00 : −6,7 %. C'est la marge du bookmaker, pas un avantage.
- **L'edge annoncé ne prédit pas le gain** : edge < −3 % : −6 % de retour ; edge 3-6 % : −0,2 % ; edge ≥ 6 % : −2,9 % avec 55,6 % réels pour 64,5 % annoncés.
- **Seuls segments légèrement positifs** (à confirmer, échantillon trop petit pour conclure) : Total buts du match (+3,6 %, 454 jambes), Total équipe 2 (+2,4 %, 181 jambes).
- **Un coupon cumule les marges** : 4 jambes à 4-5 % de marge chacune = environ −17 % d'espérance avant toute erreur du modèle. Plus de jambes = plus de perte attendue.
- Le modèle seul surestime (82-85 % annoncés sur les handicaps et « moins de X buts » d'une équipe) ; le marché prédit mieux que lui (meilleur score de Brier à 80 % de marché).

**Conclusion honnête : la rentabilité durable n'est pas démontrée et ne peut pas être promise.** Elle ne peut venir que d'un avantage mesuré, jamais d'un réglage.

## Plan (par ordre de valeur)
1. **Mesurer, pas supposer.** Chaque semaine : retour par unité misée, Brier, écart annoncé/réel par catégorie (objectif suivi, `docs/objectif_suivi.md`). Ajouter la **valeur de clôture (CLV)** : cote prise vs cote juste avant le match ; un CLV moyen positif sur 300+ paris est la seule preuve rapide d'un avantage réel.
2. **Backtest sur l'historique déjà en base** (8 849 matchs depuis 2022, 35 887 cotes historiques, `moteur/backtest.py`) : prouver ou réfuter un avantage par catégorie AVANT de jouer. Ne garder que les catégories à retour positif avec intervalle de confiance au-dessus de −2 %.
3. **Apprendre sur TOUS les paris candidats, pas seulement ceux choisis** : juger après match l'ensemble du catalogue (biais de sélection supprimé) et recalibrer par catégorie par régression isotonique, remplaçant la table de biais fixe.
4. **Moins de marge payée** : comparer plusieurs bookmakers et prendre la meilleure cote par pari ; privilégier 1 à 3 jambes ; Pinnacle comme référence de « vraie » probabilité.
5. **Gestion de mise** : mise fixe fractionnée (Kelly ¼ plafonné à 1-2 % de la bankroll), arrêt après une série de pertes, bankroll séparée du reste.
6. **Meilleures données** : xG, compositions, repos/congestion, motivation ; une feature n'est conservée que si elle améliore le Brier en validation chronologique.

## Règle de gouvernance
Aucun changement de règle sans mesure avant/après sur au moins 100 jambes ; tout résultat négatif est consigné tel quel.

## Résultat du test historique (17/12/2026) — pari « à l'aveugle » sur les cotes en base
Données : 2 052 matchs avec score et cotes captées (table `cotes`), marchés Over/Under du match, de l'équipe 1 et de l'équipe 2, lignes entières et demies (mise rendue si le total tombe pile). Retour par unité misée, mise fixe, sans modèle ni choix :

| Tranche de cote | Retour (Over) | Retour (Under) |
|---|---|---|
| < 1,30 | −5 à −6 % | −2 à −6 % |
| 1,30-1,50 | −4 à −7 % | −3 à −4 % |
| 1,50-1,80 | −4 à −9 % | **+1 à +2,5 %** (non significatif : l'intervalle de confiance contient 0) |
| 1,80-2,50 | −2 à −15 % | −0 à −5 % |
| ≥ 2,50 | −7 à −31 % | −11 à −19 % |

Lecture : aucun segment n'est significativement positif ; les cotes élevées (≥ 2,50) perdent le plus (biais favori/outsider classique) ; les « Under » de cote moyenne (1,50-1,80) sont les seuls proches de l'équilibre. Le marché est donc globalement efficace après marge : un gain durable ne peut venir que d'un modèle meilleur que le marché sur des segments précis, à prouver par le CLV et un backtest hors échantillon avant toute mise. Limite : plusieurs lignes d'un même match sont corrélées, les intervalles sont donc un peu trop étroits.

## Mise en place (17/12/2026) : enregistrement de TOUS les paris candidats
- Constat : `hist_cotes` n'avait rien reçu depuis le 12/10/2026 car le chemin « agent » des runs retournait avant la capture, et `juger_cotes_en_attente` n'était appelée nulle part.
- Désormais, chaque run agent enregistre tous les paris candidats (cote vue au moment du choix, probabilité et edge de Python, catégorie, match) dans `hist_cotes` (une ligne par pari et par jour, première cote vue conservée), sans toucher au coupon.
- Chaque passage de vérification juge ces paris une fois les matchs terminés (même règles que les jambes de coupon ; au plus 25 matchs avec statistiques détaillées par passage pour ménager le quota API-Football).
- Lecture après 3-4 semaines : retour, calibration et écart modèle/marché par catégorie sur TOUS les candidats, sans biais de sélection. Pas encore fait : la cote de clôture (CLV).

## Peut-on améliorer les 35 % du modèle ? (25/12/2026)
**Correction** : `fd_matchs` contient 18 681 matchs (2016-2026) avec tirs, corners, cartons et cotes d'ouverture/clôture Pinnacle et Bet365. Le document disait à tort que les cotes historiques manquaient.

| Test | Échantillon | Résultat |
|---|---|---|
| Poids optimal d'un modèle Dixon-Coles face à Pinnacle (Phase 4) | 10 791 matchs | **0 %** |
| Mélange de production, jambes jugées (Brier) | 1 397 | marché 0,2076 ; 10 % : 0,2074 ; 35 % : 0,2089 ; modèle seul 0,2259 |
| Idem, buts, tous les candidats | 1 503 lignes, 69 matchs | 0 % : 0,1592 ; 10 % : 0,1602 ; 35 % : 0,1647 (écart 35-10 : 0,0045 ± 0,0032) |
| Idem, corners, tous les candidats | 1 462 lignes, 47 matchs | 0 % : 0,1866 ; 35 % : 0,1838 (non significatif) |
| Ajouter Pinnacle à Bet365, Plus/Moins 2,5 | 11 513 matchs | aucun gain (0,00004 ± 0,00008) |

**Cote Bet365 comparée au prix juste Pinnacle, à l'ouverture (1X2 et Plus/Moins 2,5)** : retour de −2,5 à −9,9 % quand la cote est plus de 3 % sous le prix juste ; environ 0 % (marge 10 à 15 points) quand elle est au-dessus (surtout des cotes >= 3). Comparer les prix réduit la perte, sans gain prouvé.

**Décision** : marchés de buts à 90 % marché / 10 % modèle ; statistiques inchangées (65/35).
**Suite** : (1) comparer chaque cote 1xBet au prix juste Pinnacle (API-Football, identifiant 4) ; (2) enregistrer la cote de clôture ; (3) moteur par équipe pour tirs et tirs cadrés, meilleur que 1xBet en Phase 6 (environ 3 sigma, petit échantillon), si 1xBet ressert ces marchés ; (4) compositions officielles une heure avant le match.

## Comparaison Pinnacle : étape 1, observation (25/12/2026)
- L'appel `/odds` ne filtre plus sur 1xBet : la même réponse fournit aussi Pinnacle, sans appel supplémentaire.
- `bet_agent/reference_pinnacle.py` calcule pour chaque pari la probabilité Pinnacle sans marge et la valeur de la cote 1xBet (cote x probabilité - 1), enregistrées dans `hist_cotes` (`proba_pinnacle_pct`, `ev_pinnacle_pct`).
- Aucun effet sur le choix des paris. Étape 2, à décider après environ 3 semaines de paris jugés : écarter les paris très en dessous du prix juste si leur retour est nettement plus mauvais.
