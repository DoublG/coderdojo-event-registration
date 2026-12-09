# French texts for the user-journey PDFs ("vous", like the site; terms as in locale/fr_BE).
UI = {
    "brand": "CoderDojo Belgique · parcours utilisateur",
    "who": "Captures d'écran du site de développement (données de démonstration), connecté en tant que <b>{who}</b>, 17 octobre 2026.",
    "journey": "Le parcours",
    "steps": "Étapes de ce document",
    "foot": "coolregistration.localhost · généré à partir de l'application en service",
    "step": "Étape",
    "continued": "(suite)",
    "footer": "CoderDojo Belgique · parcours : {title}",
}

WHO = {
    "parent": "guardian-5 (parent de Lotte, 14 ans, et d'Olivia, 16 ans)",
    "ninja": "guardian-5-child-1 (Lotte, 14 ans, propre compte, dojo d'attache Zonnebeke)",
    "volunteer": "guardian-11 / guardian-2 / guardian-3 (candidats) et mentor-51-1 (mentor au Dojo Westerlo)",
    "champion": "owner-51-dojo-westerlo (champion du Dojo Westerlo)",
    "reviewer": "org-sofie-claes (rôle d'évaluateur à l'organisation, connexion en deux étapes)",
    "organisation": "org-priya-nair (rôle d'administrateur à l'organisation, connexion en deux étapes)",
}

INTRO = {
    "parent": (
        "Parent",
        "Un parent ou tuteur trouve un dojo, crée un compte famille et inscrit ses enfants aux sessions. Les parents n'ont besoin ni d'approbation ni d'extrait de casier judiciaire : ils ne gèrent que leurs propres enfants.",
        [
            "Découvrir les dojos et les sessions sans compte",
            "Créer en une fois un compte famille avec les enfants",
            "Suivre les ceintures, badges et l'historique de chaque enfant",
            "Inscrire à une session, répondre aux questions du dojo et recevoir l'e-mail de confirmation",
            "Gérer les e-mails, la sécurité de connexion et la vie privée",
        ],
    ),
    "ninja": (
        "Ninja",
        "Un enfant de 7 à 17 ans qui fréquente un dojo. La plupart des ninjas ne se connectent jamais ; un parent peut leur donner leur propre compte, pour suivre leurs progrès et s'inscrire eux-mêmes.",
        [
            "Se connecter avec le compte créé par un parent",
            "Voir ses ceintures, badges et l'historique des sessions",
            "Découvrir les parcours d'apprentissage",
            "S'inscrire soi-même à une session",
            "Gérer sa propre sécurité de connexion",
        ],
    ),
    "volunteer": (
        "Bénévole (mentor)",
        "Un adulte qui veut aider dans un dojo. Devenir mentor est une approbation unique du compte : une candidature et un extrait de casier judiciaire valable. Ensuite, il peut rejoindre l'équipe de n'importe quel dojo et animer des sessions.",
        [
            "Poser sa candidature comme mentor (ou pour lancer un dojo)",
            "Envoyer l'extrait de casier quand il est demandé",
            "Attendre la décision des évaluateurs",
            "Travailler dans l'espace de gestion du dojo : sessions et présences",
            "Décerner ceintures et badges, gérer l'équipe, rejoindre d'autres dojos",
        ],
    ),
    "champion": (
        "Champion",
        "La personne qui dirige un dojo. Le champion peut tout ce que peut un mentor, plus le statut du dojo, les informations de santé des enfants, les e-mails aux familles du dojo et ses clients API.",
        [
            "Suivre le tableau de bord et la prochaine session",
            "Tenir à jour le profil public du dojo",
            "Planifier et publier les sessions, gérer la liste d'attente, prévenir les familles d'un changement",
            "Prendre les présences, gérer l'équipe et les membres",
            "Publier des nouvelles, écrire aux familles, connecter des applications",
        ],
    ),
    "reviewer": (
        "Évaluateur",
        "Un rôle de l'organisation qui évalue uniquement les extraits de casier et décide des candidatures de bénévoles, dans le groupe Bénévoles du tableau de bord de l'organisation.",
        [
            "Se connecter en deux étapes",
            "Traiter la file des extraits de casier",
            "Valider ou refuser un document (qui est ensuite supprimé)",
            "Approuver ou refuser les candidatures de mentor et de champion",
        ],
    ),
    "organisation": (
        "Administrateur de l'organisation",
        "L'équipe et le conseil d'administration de CoderDojo Belgique. Le tableau de bord de l'organisation couvre les dojos et leurs équipes, la communication, le site public, les distinctions, les demandes liées à la vie privée, les personnes et la sécurité ; l'admin Django ne sert qu'aux interventions techniques, sur demande.",
        [
            "Une vue d'ensemble : ce qui est à traiter, l'organisation en chiffres",
            "Chaque dojo et son équipe, accès temporaire à l'administration d'un dojo",
            "Campagnes e-mail, segments, parcours automatiques et modèles",
            "Suivre la file d'attente des e-mails",
            "Promotions, sponsors et distinctions",
            "Demandes liées à la vie privée, personnes et rôles, politique de connexion",
            "Journal d'audit et accès limité dans le temps à l'admin Django",
        ],
    ),
}

STEPS = {
    "parent": {
        "home": (
            "Découvrir CoderDojo",
            "Un parent arrive sur la page d'accueil. Les événements à la une défilent en haut, un par un, et la recherche de dojos et le carrousel des prochaines sessions sont là tout de suite, sans compte.",
        ),
        "finder": (
            "Trouver un dojo près de chez vous",
            "La recherche classe les dojos selon la distance depuis une adresse tapée, la position du navigateur ou (connecté) le code postal de la famille, et les filtre par langue et parcours d'apprentissage ; chaque filtre appliqué s'affiche en étiquette qui le retire.",
        ),
        "dojo": (
            "La page d'un dojo",
            "Chaque dojo a sa page avec ses langues, ses prochaines sessions, son équipe, ses nouvelles et les parcours d'apprentissage qu'il propose.",
        ),
        "events": (
            "Parcourir les sessions",
            "Toutes les prochaines sessions, près d'un lieu ou non, filtrables par dojo, date, âge, langue et parcours d'apprentissage.",
        ),
        "event-full": (
            "Une session complète",
            "Quand une session est complète, les familles peuvent encore s'inscrire sur la liste d'attente ; elles avancent automatiquement quand une place se libère.",
        ),
        "signup": (
            "Créer un compte famille",
            "Inscription en libre-service : les coordonnées du parent, une ligne par enfant (d'autres avec « Ajouter un enfant »), la langue des e-mails et des consentements facultatifs. Aucune approbation nécessaire : le compte est prêt dès que le parent ouvre le lien envoyé par e-mail qui confirme l'adresse.",
        ),
        "check-inbox": (
            "Confirmer l'adresse e-mail",
            "Le compte n'est pas encore actif : nous envoyons un lien à l'adresse indiquée, pour vérifier qu'elle appartient bien au parent. Tant qu'il n'est pas ouvert, le compte ne peut pas être utilisé ; sans confirmation, il est supprimé après une semaine.",
        ),
        "activation-mail": (
            "L'e-mail de confirmation",
            "Le lien fonctionne une fois, pendant trois jours. Pas inscrit ? L'e-mail peut être ignoré.",
        ),
        "confirm": (
            "Un clic pour confirmer",
            "Ouvrir le lien ne fait que demander ; le bouton confirme l'adresse. Le parent se connecte ensuite avec son mot de passe et arrive là où il allait, par exemple la page d'inscription d'une session.",
        ),
        "account": (
            "La page du compte de la famille",
            "Après la connexion, la page du compte montre les coordonnées du parent (modifiables sur place), chaque enfant, ses places à venir (et sa position sur la liste d'attente) et des liens vers les préférences e-mail, la sécurité et la vie privée.",
        ),
        "child": (
            "La page d'un enfant",
            "Par enfant : coordonnées, ceinture, badges, sessions suivies et à venir, s'il a son propre compte, et ses responsables, où un parent en invite un autre (l'autre parent, un grand-parent).",
        ),
        "event": ("Choisir une session", "Le parent ouvre une session du dojo d'attache de l'enfant."),
        "pick-children": (
            "Choisir quels enfants participent",
            "La page d'inscription liste les enfants de la famille ; ceux déjà inscrits sont indiqués.",
        ),
        "picked": (
            "Répondre aux questions du dojo et confirmer",
            "Cochez les enfants. Si le dojo pose une question, par exemple si l'enfant apporte son propre ordinateur portable, chaque enfant coché reçoit les questions, auxquelles on répond par oui ou par non. Ensuite, confirmez.",
        ),
        "confirmed": (
            "Inscrit",
            "La place est confirmée immédiatement (ou l'enfant passe sur la liste d'attente), avec les réponses données, et un e-mail de confirmation est mis en file d'envoi.",
        ),
        "mail": (
            "L'e-mail de confirmation",
            "La confirmation arrive dans la langue choisie par le parent (ici le néerlandais), avec les réponses aux questions du dojo. Pendant le développement, chaque e-mail aboutit dans Mailpit.",
        ),
        "answers": (
            "Modifier les réponses",
            "Jusqu'au début de la session, « Modifier les réponses » à côté de chaque place permet à la famille de les changer (ou de répondre à une question ajoutée plus tard par le dojo). L'équipe du dojo reçoit une notification.",
        ),
        "mail-prefs": (
            "Préférences e-mail",
            "Le parent choisit les types d'e-mails qu'il reçoit, coupe les nouvelles d'un dojo, et donne ou retire son consentement par enfant.",
        ),
        "security": (
            "Sécurité de connexion",
            "Connexion en deux étapes facultative (application d'authentification, passkeys, codes de secours), ou liens de connexion au lieu d'un mot de passe.",
        ),
        "delete": (
            "Vie privée : télécharger ou supprimer",
            "Depuis la page du compte, la famille télécharge toutes ses données, ou supprime le compte après confirmation avec le mot de passe.",
        ),
    },
    "ninja": {
        "login": (
            "Se connecter avec son propre compte",
            "Un parent peut donner à un enfant (7–17 ans) son propre compte, avec un mot de passe ou des liens de connexion (la connexion en deux étapes est aussi possible). L'enfant se connecte avec le nom d'utilisateur reçu par le parent.",
        ),
        "me": (
            "Mes ceintures, badges et mon historique",
            "Le ninja voit sa ceinture actuelle et qui l'a décernée, ses badges (avec la progression vers le prochain bracelet) et chaque session à laquelle il a participé. Il peut regarder, pas modifier : ses données restent chez le parent (seul son avatar, choisi parmi les avatars standard, il le change lui-même).",
        ),
        "pathway": (
            "Découvrir un parcours d'apprentissage",
            "Les parcours (Scratch, Python, développement web, ...) montrent les étapes et projets qu'un ninja peut réaliser au dojo.",
        ),
        "event": ("Trouver la prochaine session", "Le ninja parcourt les sessions comme tout le monde ..."),
        "signup": (
            "... et s'inscrit lui-même",
            "Avec son propre compte, un ninja ne peut inscrire que lui-même, et répond lui-même aux questions du dojo. Le parent reçoit toujours l'e-mail de confirmation.",
        ),
        "done": (
            "Place confirmée",
            "La place est confirmée et apparaît sur la page du ninja et sur celle du compte du parent, où chacun peut l'annuler.",
        ),
        "security": (
            "Sa propre sécurité de connexion",
            "Le compte d'un ninja a les mêmes options de connexion que celui d'un adulte, connexion en deux étapes comprise. Le parent est averti de chaque changement.",
        ),
    },
    "volunteer": {
        "register": (
            "Devenir bénévole",
            "La page d'inscription présente les possibilités : un compte famille, aider dans un dojo comme mentor, ou lancer un dojo comme champion. Les bénévoles utilisent d'abord un compte ordinaire.",
        ),
        "sign-up": (
            "Un compte sans enfants",
            "Sans enfants à inscrire, on dispose d'une inscription courte : vos coordonnées et votre manière de vous connecter, rien sur des enfants. Une fois votre adresse confirmée grâce à l'e-mail envoyé et vous connecté, vous passez à la candidature choisie.",
        ),
        "apply-mentor": (
            "Poser sa candidature comme mentor",
            "Une fois connecté, tout adulte peut poser sa candidature comme mentor : éventuellement avec un dojo, ses compétences et ses disponibilités, en acceptant l'extrait de casier judiciaire. L'approbation comme mentor vaut une fois par compte, pas par dojo.",
        ),
        "apply-champion": (
            "Ou lancer un dojo",
            "Lancer un dojo, c'est la candidature de champion : région, lieu proposé et horaire. Un champion approuvé crée lui-même son dojo.",
        ),
        "check-requested": (
            "L'extrait de casier est demandé",
            "Après la candidature, un évaluateur demande l'extrait de casier judiciaire (modèle 2). La page du compte et un lien envoyé par e-mail mènent tous deux à l'envoi du document.",
        ),
        "upload": (
            "Envoyer le document",
            "Le document est conservé en privé (pas d'URL publique), seuls les évaluateurs le voient, et il est supprimé dès qu'ils décident : seule la décision est conservée.",
        ),
        "waiting": (
            "En attente d'évaluation",
            "Une fois envoyé, le compte indique que l'extrait attend un évaluateur. Les évaluateurs reçoivent un e-mail quotidien tant que des documents attendent.",
        ),
        "landing": (
            "Un mentor approuvé se connecte",
            "Une fois approuvé et dans l'équipe d'un dojo, la connexion mène directement à l'espace de gestion du dojo. Le sélecteur en haut de la barre latérale liste chaque dojo où il aide.",
        ),
        "events": (
            "Les sessions du dojo",
            "Les mentors voient et gèrent les sessions du dojo : publier, clôturer les inscriptions, rouvrir.",
        ),
        "event": (
            "Une session",
            "Les données, le statut, l'équipe et les parcours d'apprentissage de la session, modifiables sur place, plus un lien pour prendre les présences. La carte Questions d'inscription contient jusqu'à cinq questions oui/non auxquelles les familles répondent par enfant (ici : apporte-t-il son propre ordinateur), avec les réponses reçues. Écrire aux familles prévient les familles qui ont une place ou sont sur la liste d'attente d'un changement.",
        ),
        "attendance": (
            "Prendre les présences à l'entrée",
            "Le jour même, le mentor indique chaque enfant présent ou absent (htmx, sans recharger la page). Chaque ligne montre la ceinture de l'enfant, sa régularité, les réponses de la famille aux questions d'inscription (comptées en haut : combien d'ordinateurs apporter ; l'équipe en corrige une sous Réponses) et « En visite » pour les enfants d'un autre dojo ; l'équipe de la session figure aussi, pour l'assurance. Un enfant du dojo venu sans s'inscrire s'ajoute avec Ajouter un enfant de votre dojo.",
        ),
        "registrations": (
            "Qui vient, et qui attend",
            "Chaque session a une page Inscriptions : les enfants qui ont une place et la liste d'attente dans son ordre, avec le nom de leurs parents, pour que l'équipe trouve le bon enfant quand une famille téléphone. Retirer annule une place pour la famille ; Donner une place attribue une place libre à un enfant de la liste d'attente.",
        ),
        "marked": (
            "Présent",
            "Un clic indique un enfant présent et met à jour le compteur « N sur M présents ». Les badges de palier (bracelets) suivent automatiquement les présences.",
        ),
        "belt": (
            "Décerner une ceinture",
            "Les mentors décernent ceintures et badges ponctuels depuis la même liste. L'historique des ceintures ne fait que s'allonger et conserve qui l'a décernée et à quel titre.",
        ),
        "team": (
            "L'équipe du dojo",
            "Chaque mentor actif peut accepter les demandes pour rejoindre l'équipe, ajouter des mentors approuvés et promouvoir un ninja jeune mentor.",
        ),
        "join": (
            "Rejoindre un autre dojo",
            "Un mentor approuvé peut demander à rejoindre l'équipe de n'importe quel dojo depuis sa page publique ; l'équipe accepte ou refuse.",
        ),
    },
    "champion": {
        "dashboard": (
            "Le tableau de bord du dojo",
            "La page d'accueil du champion : ce qui demande de l'attention (demandes pour rejoindre l'équipe, présences pas encore notées, brouillons ou sessions sans équipe, extraits de casier de l'équipe qui expirent), la prochaine session avec ses places et les réponses aux questions d'inscription, les sessions à venir sous forme d'agenda, les ninjas en nombres par étape et les chiffres de l'année.",
        ),
        "settings": (
            "Paramètres du dojo",
            "En haut, le statut du dojo : seul le champion lance le dojo, le met en sommeil ou l'archive (jamais avec des sessions ouvertes) et le rouvre. En dessous, tout ce qui figure sur la page publique du dojo : nom, description dans chaque langue du dojo, icône, adresse (géolocalisée à l'enregistrement), coordonnées et parcours d'apprentissage, et ce qui se passe quand une place se libère : l'enfant qui attend depuis le plus longtemps avance tout seul, ou l'équipe choisit.",
        ),
        "default-questions": (
            "Questions d'inscription par défaut",
            "Sous le profil, les questions d'inscription par défaut du dojo : des questions oui/non que chaque nouvelle session reprend (ici celle de l'ordinateur), dans chaque langue du dojo. Chaque session peut les modifier sur sa propre page.",
        ),
        "events": (
            "Sessions",
            "Toutes les sessions du dojo avec leur statut (brouillon, ouverte, clôturée) et l'étape suivante en un clic.",
        ),
        "new-event": (
            "Planifier une nouvelle session",
            "Une nouvelle session : date et heures (notation belge), places, âges, public (p. ex. une session pour filles), une bannière de la bibliothèque d'images ou envoyée, l'équipe (chaque personne cochée reçoit une invitation par mail et fait partie de l'équipe dès qu'elle dit oui ; les mentors peuvent aussi s'ajouter eux-mêmes) et les parcours d'apprentissage, au besoin quand les inscriptions ouvrent et ferment, et une épingle sur la carte là où elle a lieu (la recherche de sessions trouve par elle les sessions proches d'un lieu ; sans épingle, c'est l'emplacement du dojo qui compte). Elle reprend les questions d'inscription par défaut du dojo et commence en brouillon ; la publier ouvre les inscriptions et les familles reçoivent l'e-mail des nouvelles sessions.",
        ),
        "event": (
            "Une session complète avec liste d'attente",
            "La page de la session montre les places prises et la liste d'attente ; quand une famille annule, ou que l'équipe ajoute des places, les premiers enfants en attente avancent et leurs familles reçoivent un e-mail. Sa carte Questions d'inscription pose aux familles des questions oui/non par enfant (ici celle de l'ordinateur), avec les totaux pour les places confirmées et la liste d'attente. Écrire aux familles sert à les prévenir d'un changement ; après l'enregistrement d'un nouveau lieu, de nouveaux horaires ou d'un autre nombre de places, la carte propose l'e-mail préparé qui convient.",
        ),
        "registrations": (
            "Les inscriptions et la liste d'attente",
            "Les places et la liste d'attente, avec le nom des parents. Retirer demande d'abord confirmation et annule la place pour une famille qui a téléphoné ou écrit (avec l'e-mail pour la prévenir, si la case est cochée) ; Donner une place attribue une place libre à un enfant de la liste d'attente. Qu'une place libre aille d'elle-même à l'enfant qui attend depuis le plus longtemps ou que l'équipe choisisse se règle par dojo et par session. Télécharger la liste donne un CSV sans informations de santé ni coordonnées.",
        ),
        "notify": (
            "Prévenir les familles d'un changement",
            "Un e-mail préparé sur un nouveau lieu, de nouveaux horaires ou le nombre de places (avec la situation d'avant, pour que l'e-mail dise ce qui a changé), ou un message de l'équipe, aux familles qui ont une place, à celles sur la liste d'attente ou aux deux, avec le nombre pour chacune. Aperçu montre l'e-mail tel que la première famille le reçoit ; chaque famille le reçoit dans sa propre langue, avec le texte de l'équipe dans cette langue s'il a été écrit.",
        ),
        "notified": (
            "Envoyé",
            "L'e-mail part aux parents et tuteurs de chaque enfant du groupe (et au compte propre d'un enfant qui a une adresse), un e-mail par famille. La page de la session montre ce qui a été envoyé, quand, à combien de comptes et par qui. Les familles ne peuvent pas désactiver ces e-mails : une session en envoie au plus trois par jour.",
        ),
        "notice-mail": (
            "L'e-mail que reçoivent les familles",
            "Dans la langue d'e-mail de la famille, avec les données de la session et le texte de l'équipe. Les réponses vont à l'adresse du dojo.",
        ),
        "cancel": (
            "Annuler une session",
            "Annuler la session… demande d'abord confirmation. Une session annulée reste sur sa page, marquée comme annulée, pour que les familles qui la consultent voient ce qui s'est passé ; personne ne peut plus s'inscrire, elle disparaît des listes de sessions et des rappels, et les inscriptions sont conservées. Si la case est cochée, les familles reçoivent l'e-mail d'annulation préparé avec un mot facultatif de l'équipe. Elle peut être rouverte plus tard.",
        ),
        "attendance": (
            "Présences avec informations de santé",
            "La liste de présences du champion montre aussi les allergies et informations de santé de la famille, uniquement pour les enfants avec une place confirmée, et chaque consultation est enregistrée dans le journal d'audit. Les réponses aux questions d'inscription figurent sur chaque ligne, avec les totaux en haut.",
        ),
        "team": (
            "Gérer l'équipe",
            "Accepter les demandes pour rejoindre l'équipe, ajouter des mentors, promouvoir des jeunes mentors, et transmettre le rôle de champion à un mentor actif.",
        ),
        "members": (
            "Membres",
            "Les enfants dont c'est le dojo d'attache, avec un bouton pour en promouvoir un jeune mentor.",
        ),
        "updates": ("Nouvelles", "De courts messages « De ce dojo » sur la page publique du dojo."),
        "mail": (
            "E-mails aux familles",
            "Le champion écrit aux familles du dojo (ou à sa propre équipe), quelques fois par mois au plus. L'équipe voit des nombres, jamais les adresses des familles.",
        ),
        "mail-new": (
            "Écrire un e-mail",
            "Objet et message dans chaque langue du dojo et un public préparé (toutes les familles, l'âge ou la ceinture d'un enfant, ...). Les familles répondent directement à l'adresse du dojo et peuvent couper les nouvelles d'un seul dojo.",
        ),
        "api": (
            "Clients API",
            "Pour les applications qui travaillent pour le dojo (p. ex. scanner les enfants à l'entrée) : OAuth 2.0 client credentials avec des droits sur les présences, réservé au champion.",
        ),
    },
    "reviewer": {
        "login-2fa": (
            "Connexion en deux étapes",
            "Les évaluateurs voient des extraits de casier judiciaire ; ce compte se connecte donc après le mot de passe avec un code d'une application d'authentification (passkeys et codes de secours fonctionnent aussi). L'organisation peut l'imposer par rôle.",
        ),
        "checks": (
            "Extraits de casier",
            "L'évaluateur arrive dans le groupe Bénévoles, les seules pages que ce rôle ouvre. La file : documents à évaluer, extraits en attente d'un document, et extraits expirés ou bientôt expirés.",
        ),
        "check": (
            "Évaluer un extrait",
            "L'extrait d'une personne : téléchargez le document, puis validez-le ou refusez-le. Les deux décisions suppriment le document immédiatement ; seuls la décision, l'évaluateur et la date d'expiration sont conservés. L'ouverture de cette page est enregistrée dans le journal d'audit.",
        ),
        "applications": (
            "Candidatures",
            "Candidatures de mentor et de champion, avec l'état de l'extrait de casier de chaque candidat.",
        ),
        "application": (
            "Décider d'une candidature",
            "Avec un extrait valable, l'évaluateur approuve (un mentor approuvé peut alors rejoindre des dojos, un champion en créer un) ou refuse. Personne ne décide de sa propre candidature ou de son propre extrait.",
        ),
    },
    "organisation": {
        "overview": (
            "Vue d'ensemble",
            "La connexion (en deux étapes) mène à la vue d'ensemble de l'organisation : ce qui est à traiter, chaque fois avec un bouton vers la page qui s'en occupe, CoderDojo Belgium en chiffres (dojos membres, séances, personnes ; uniquement des nombres), une carte des dojos actifs par province avec un point par dojo et des liens rapides vers les pages que votre rôle ouvre. La barre latérale regroupe les pages par domaine (Dojos, Communication, Site public, Ninjas, Comptes, Organisation), et le sélecteur liste aussi les événements propres à l'organisation (Coolest Projects, CoderDojo Girlz).",
        ),
        "dojos": (
            "Tous les dojos",
            "Tous les dojos : leur statut, leur province, leur champion, la taille de leur équipe et leur prochaine séance, avec une recherche par dojo ou par membre de l'équipe, et des filtres par statut ou par ce qui est à traiter.",
        ),
        "dojo": (
            "Un dojo",
            "Qui fait partie de l'équipe, avec leurs coordonnées et leurs extraits de casier, et l'accès temporaire à l'administration du dojo : 12 heures, avec une raison et votre mot de passe, uniquement avec un extrait valable. Le champion et les autres administrateurs sont prévenus.",
        ),
        "campaigns": (
            "Campagnes",
            "Des envois uniques à un segment, avec leurs résultats (en file, envoyés, revenus, bloqués).",
        ),
        "campaign": (
            "Une campagne",
            "Modifier un brouillon, le prévisualiser dans chaque langue, voir le nombre de destinataires et un échantillon, s'envoyer un test, puis lancer (maintenant ou planifié). Le public est figé au lancement.",
        ),
        "segments": ("Segments", "Des publics décrits sans code, avec des nombres en direct."),
        "segment": (
            "Le constructeur de segments",
            "Des groupes de règles sur les comptes ou sur « le même enfant » (âge, genre, ceinture, dojo d'attache, engagement, distance à un dojo, ...), combinés par ET ou OU et imbriqués. Les règles sur les enfants n'atteignent que les parents qui ont donné leur consentement.",
        ),
        "journeys": (
            "Parcours automatiques",
            "Des campagnes permanentes qui tournent chaque jour, p. ex. un e-mail « tu nous manques » la semaine où un enfant risque de décrocher.",
        ),
        "templates": (
            "Modèles d'e-mail",
            "Chaque e-mail que le site envoie, en anglais, néerlandais et français, et ce qui l'utilise.",
        ),
        "queue": (
            "File d'attente des e-mails",
            "E-mails en attente et en échec, retours et adresses bloquées, avec un avertissement quand les workers semblent arrêtés. Les e-mails en échec se renvoient en un clic (un par un ou tous ensemble), une adresse se bloque à la main quand quelqu'un demande d'arrêter, et se débloque dès qu'elle fonctionne à nouveau.",
        ),
        "mail-log": (
            "Journal des e-mails",
            "Chaque e-mail envoyé par le site, du plus récent au plus ancien, à rechercher par adresse ou objet et à filtrer par statut ou type : pour répondre à « ont-ils reçu notre e-mail ? ». Un objet ouvre cet e-mail.",
        ),
        "mail": (
            "Un e-mail",
            "Ce qu'est devenu un e-mail (modèle, langue, tentatives, réponse du serveur de messagerie, rebonds) et son texte tel qu'il a été envoyé. Les liens qui fonctionnent à eux seuls, comme le lien de désinscription ici, apparaissent comme [lien masqué] ; le texte complet n'est que dans l'admin Django.",
        ),
        "promotions": (
            "Promotions",
            "Mettre en avant des événements (p. ex. Coolest Projects) sur la page d'accueil et ailleurs, pour une période donnée.",
        ),
        "sponsors": ("Sponsors", "« Rendu possible par » sur la page d'accueil."),
        "awards": (
            "Distinctions",
            "Seule l'organisation crée les badges : des badges ponctuels que les dojos décernent, et des badges de palier liés aux présences (qui peuvent donner une ceinture).",
        ),
        "privacy": (
            "Demandes liées à la vie privée",
            "Retrouver n'importe quel compte pour en télécharger les données, changer son adresse e-mail ou le supprimer, et voir les comptes que la rétention retient.",
        ),
        "people": (
            "Personnes",
            "Qui a quel rôle à l'organisation (administrateur, conseil, évaluateur), les invitations pour les personnes sans compte, et les accès ouverts à l'admin Django.",
        ),
        "security": (
            "Politique de connexion",
            "Quels rôles doivent se connecter en deux étapes ou avec une passkey, à partir de quelle date ; et désactiver la connexion en deux étapes de quelqu'un qui a perdu son téléphone.",
        ),
        "audit": (
            "Journal d'audit",
            "Qui a modifié quoi, et qui a consulté des données sensibles. En lecture seule ; les champs de santé et de sécurité restent masqués.",
        ),
        "django-admin": (
            "L'admin Django sur demande",
            "L'admin Django ne sert qu'aux interventions techniques : un rôle de l'organisation la demande avec un motif et son mot de passe, pour 12 heures, et les autres administrateurs sont avertis.",
        ),
    },
}
