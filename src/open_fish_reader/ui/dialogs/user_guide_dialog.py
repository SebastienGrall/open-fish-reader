from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWidget


class UserGuideDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Guide rapide")
        self.resize(820, 680)

        browser = QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.setHtml(_GUIDE_HTML)
        browser.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(browser, stretch=1)
        layout.addWidget(buttons)


_GUIDE_HTML = """
<h1>Open Fish Reader</h1>
<p><b>Dépouillement vidéo et saisie des passages piscicoles</b></p>

<h2>1. Ouvrir une station</h2>
<ol>
  <li>Cliquez sur <b>Ouvrir une station</b>.</li>
  <li>Sélectionnez le dossier racine de la station.</li>
  <li>Choisissez ensuite une journée avec <b>Choisir la journée</b>.</li>
</ol>

<h2>Opérateur, temps et journées traitées</h2>
<ul>
  <li>L'opérateur est demandé à la première ouverture d'une journée ; il se change dans
      <b>Configuration &gt; Opérateur du dépouillement…</b> ou en cliquant sur son nom
      dans la barre d'état.</li>
  <li>Le chronomètre (⏱, en bas à droite) donne le temps passé sur la journée. Il démarre
      à la première lecture et compte pendant la lecture ; en pause, il ne compte que 30 s
      après la dernière action (clic, touche) : une pause café n'est pas comptée.</li>
  <li>Le bouton <b>Temps de dépouillement</b> donne le temps par jour, semaine, mois ou
      année et par opérateur (selon la date des vidéos ou du dépouillement), avec
      <b>Exporter CSV…</b>.</li>
  <li>Cochez <b>Journée traitée</b> au-dessus de la vidéo quand la journée est finie.
      L'état, l'opérateur et le temps passé s'affichent dans le choix des journées.</li>
</ul>

<h2>2. Naviguer dans les vidéos</h2>
<ul>
  <li>Utilisez les boutons du bandeau inférieur ou les flèches du clavier.</li>
  <li><b>Espace</b> lance ou met en pause la lecture.</li>
  <li>Le <b>curseur sous la vidéo</b> indique la position dans la séquence (temps écoulé / durée) :
      cliquez ou glissez pour vous y rendre. La lecture reprend au relâchement si elle était en
      cours.</li>
  <li>La barre <b>Journée dépouillée</b>, sous la liste des séquences, donne la part de la durée
      vidéo de la journée déjà lue (séquences lues ou avec passage). Les fichiers introuvables ne
      comptent pas ; le détail s'affiche au survol.</li>
  <li>En pause, la <b>molette</b> zoome sur l'image autour du curseur (jusqu'à ×8) ; glissez
      pour vous déplacer, double-cliquez pour revenir à l'image entière. Mesures et rectangles
      restent possibles en zoom. La lecture repart sur l'image entière.</li>
  <li><b>Configuration &gt; Vidéo dans une fenêtre séparée</b> sort le lecteur dans sa propre
      fenêtre, à placer sur un autre écran (par exemple en portrait pour une vitre haute,
      avec la zone utile). <b>F11</b> la met en plein écran, <b>Échap</b> en sort. Les raccourcis
      (Espace, flèches, espèces, + / 0 / −) fonctionnent dans les deux fenêtres. Fermer la fenêtre
      vidéo ramène le lecteur ; position et écran sont mémorisés.</li>
  <li><b>Configuration &gt; Agrandissement maximal de la vidéo</b> limite la taille de l'image
      (taille réelle, ×1,5, ×2, ×3) pour les vidéos de faible résolution, qui pixellisent une
      fois agrandies : l'image reste centrée sur fond noir. Réglage propre à chaque station.
      Agrandie, l'image est lissée.</li>
  <li>Les informations de station, journée, fichier, image et horodatage sont affichées au-dessus de la vidéo.</li>
</ul>

<h2>3. Enregistrer un passage</h2>
<ol>
  <li>Sélectionnez un taxon dans le panneau <b>Observation rapide</b>.</li>
  <li>Renseignez le nombre, la position vitre, la confiance et le commentaire si nécessaire.</li>
  <li>Validez avec <b>−1</b> pour une dévalaison, <b>0</b> pour un sens indéterminé ou <b>+1</b> pour une montaison.</li>
</ol>
<p>Le taxon reste sélectionné après l'enregistrement. Les autres champs reviennent à leurs valeurs par défaut.</p>

<h2>4. Mesurer un poisson</h2>
<ol>
  <li>Vérifiez qu'une calibration est valide dans <b>Configuration &gt; Relations taille / pixels</b>.
      Chaque relation donne les ratios proche, milieu, loin (mm/pixel) et la précision de la
      mesure (1 mm par défaut), inscrite avec chaque taille exportée vers STACOMI. <b>Corriger la relation…</b> rectifie une erreur de saisie : les tailles
      des passages mesurés avec elle sont recalculées (avertissement, et rappel s'ils ont déjà été
      exportés vers STACOMI). Si la caméra a changé, ajoutez plutôt une nouvelle calibration.</li>
  <li>Choisissez la position vitre : proche, milieu ou loin.</li>
  <li>Cliquez sur <b>Mesurer…</b>.</li>
  <li>Placez de 2 à 100 points le long de l'axe du poisson.</li>
  <li>Terminez avec <b>Entrée</b> ou un double-clic.</li>
  <li>Validez ensuite le passage avec −1, 0 ou +1.</li>
</ol>
<p><b>Ctrl+Z</b> ou Retour arrière retire le dernier point. <b>Échap</b> annule la mesure.</p>
<p>La longueur s'affiche sous le bouton pendant le tracé, en pixels et en mm. Changer la position
vitre après la mesure recalcule la taille. Sans relation taille / pixel valide à la date de l'image
(par exemple pour mesurer un objet de taille connue afin d'établir la calibration), seule la
longueur en pixels est affichée : elle n'est pas enregistrée avec le passage.</p>

<h2>5. Consulter les passages</h2>
<ul>
  <li>Ouvrez <b>Passages</b> dans la barre principale.</li>
  <li>Filtrez par date et heure.</li>
  <li>Double-cliquez pour modifier un passage.</li>
  <li>Utilisez <b>Afficher dans le lecteur</b> pour revenir à son image.</li>
  <li>Ctrl+clic ou Maj+clic permet une suppression multiple.</li>
  <li>L'export CSV reprend la période affichée.</li>
</ul>

<h2>Annoter les séquences (apprentissage automatique)</h2>
<ol>
  <li>Avant la première annotation, indiquez le sens de la station dans
      <b>Configuration &gt; Orientation de la station…</b> (côté amont de l'image).</li>
  <li>Faites un <b>clic droit sur la vidéo</b>, puis <b>Entourer un objet…</b> et tracez un
      rectangle autour de l'objet (Échap pour annuler).</li>
  <li>Choisissez la classe (taxon ou objet non poisson : bulles, feuilles, branches…) et le
      sens de déplacement (touches <b>+</b>, <b>−</b>, <b>0</b>, puis Entrée).</li>
  <li>Si la vidéo a une trace de détection (Counter 1.2.0 et plus), les zones détectées
      sont encadrées en pointillés bleus : un clic droit dans une zone propose
      <b>Annoter la zone détectée…</b>, plus rapide que le tracé. L'affichage des zones se
      règle dans le même menu.</li>
  <li>Sur une image annotée, entourez <b>tous</b> les objets présents.</li>
  <li>Cochez si besoin les <b>Conditions de la séquence</b> (bullage, luminosité, turbidité, salissures sur la vitre).</li>
  <li>Terminez par <b>Terminer la séquence</b> (avec poisson, sans poisson ou présence
      incertaine). Le bouton <b>Filtres</b> permet d'afficher les séquences à annoter.</li>
  <li><b>Jeux de données &gt; Exporter les annotations de la station…</b> produit un dossier
      à transmettre ; <b>Agréger des jeux de données…</b> fusionne les exports des différents
      postes.</li>
</ol>

<h2>Analyse : rejouer la détection</h2>
<ul>
  <li><b>Analyse &gt; Rejouer la détection…</b> refiltre les zones enregistrées par le Counter
      (traces de détection, Counter 1.2.0 et plus) : surface, dimensions, compacité,
      allongement et nombre d'images consécutives. L'équivalent en mm s'affiche d'après la
      relation taille / pixels.</li>
  <li>Portée : la séquence affichée, la journée ouverte ou plusieurs journées indexées.</li>
  <li>Le bilan indique les séquences écartées et surtout les <b>poissons perdus</b> (séquences
      avec passage saisi ou annotées avec poisson qui seraient écartées). Double-clic pour
      revoir une séquence, export CSV possible.</li>
  <li>Le filtre <b>Analyse</b> de la liste affiche les séquences conservées ou écartées.</li>
  <li>Cases <b>Zones de l'image</b> : ignorer les objets dont le centre est hors de la zone
      utile ou dans une zone d'exclusion (zones en vigueur au début de chaque séquence).</li>
</ul>

<h2>Zone utile et zones d'exclusion</h2>
<ul>
  <li><b>Configuration &gt; Zone utile de l'image (rognage)…</b> : cadre la vitre et masque les
      bords inutiles. L'affichage est recadré sur cette zone (case
      <b>Recadrer l'affichage sur la zone utile</b> pour revenir à l'image entière) et
      l'analyse peut ignorer les objets situés en dehors. Une seule zone utile par période :
      pour un nouveau cadrage, donnez une date de fin à l'ancien.</li>
  <li><b>Configuration &gt; Zones d'exclusion de l'analyse…</b> : encadrez par exemple un objet
      coincé devant la vitre ; l'analyse ignore les objets dont le centre y tombe. Plusieurs
      zones possibles, chacune avec sa période.</li>
  <li>Ouvrez une séquence avant d'ajouter une zone : le rectangle se trace sur l'image affichée
      (bouton <b>Tracer le rectangle sur l'image</b>) ou se saisit en pixels. Les dates de début
      et de fin sont incluses ; « Sans date de fin » laisse la zone en vigueur.</li>
</ul>

<h2>Réglages de l'image (luminosité, gamma)</h2>
<ul>
  <li><b>Configuration &gt; Réglages de l'image (luminosité, gamma)…</b> ouvre une fenêtre qui
      peut rester ouverte pendant la lecture.</li>
  <li><b>Image entière</b> : luminosité, contraste et gamma (au-dessus de 1, les zones sombres
      sont éclaircies sans brûler les zones claires).</li>
  <li><b>Zone réglée séparément</b> : tracez une zone sur l'aperçu, ou choisissez
      <b>Tiers bas de l'image</b>, pour éclaircir par exemple le bas de la vitre. Ses réglages
      s'ajoutent à ceux de l'image entière. Le fondu adoucit la transition sur les bords de la zone
      situés à l'intérieur de l'image.</li>
  <li>Seul l'affichage change : les vidéos, les mesures, les exports et les analyses utilisent
      l'image d'origine. Les réglages sont mémorisés pour chaque station.</li>
</ul>

<h2>Vidéos Sysipap (fichiers SNB)</h2>
<ul>
  <li><b>Import Sysipap…</b> (barre d'outils) convertit les enregistrements du logiciel
      Sysipap en station lisible par le Reader : une vidéo par séquence, avec l'heure exacte de
      chaque image (heure légale du poste Sysipap). Les fichiers d'origine ne sont pas modifiés.</li>
  <li>Une <b>séquence</b> s'arrête quand il n'y a plus d'image pendant le délai choisi (2 s par
      défaut) ; les fichiers SNB se suivent, une séquence peut donc commencer dans un fichier et
      finir dans le suivant. Les séquences longues sont coupées en parties.</li>
  <li><b>Usage quotidien</b> : « Toutes les séquences de la période ». <b>Depuis le dernier
      import</b> reprend là où le précédent s'est arrêté ; relancer un import ne refait pas ce qui
      existe déjà. Une séquence encore en cours d'enregistrement est gardée pour l'import suivant.</li>
  <li><b>Comptages SSM</b> (facultatif) : dossier des fichiers .SSM ou fichier de concaténation.
      Les comptages sont rattachés aux vidéos (espèce, sens, longueur, image où aller) et listés
      dans un tableau CSV du dossier <i>imports_sysipap</i> de la station. « Seulement les séquences
      qui contiennent un comptage » permet de revoir des passages connus, par exemple pour
      l'apprentissage. Les poissons mesurés pointent l'image où ils sont entiers ; pour les autres,
      la saisie a pu être faite un peu après le passage (lecture accélérée).</li>
  <li>La station créée s'ouvre ensuite comme une autre (<b>Ouvrir une station</b>). Pour ces
      vidéos de petite taille, voir <b>Configuration &gt; Agrandissement maximal de la vidéo</b>.</li>
  <li>Compter environ 1 à 2 s par fichier SNB de 10 Mo selon le nombre de cœurs du poste
      (5 à 10 s si l'application a été construite sans le module de décodage rapide).</li>
</ul>

<h2>Export vers la base STACOMI</h2>
<ul>
  <li><b>Export STACOMI…</b> (barre d'outils) écrit les passages de la station dans une base
      de contrôle des migrations STACOMI (PostgreSQL) : serveur, base, utilisateur et mot de passe
      (non mémorisé), puis <b>Se connecter</b>, schéma de l'organisme et dispositif de comptage.</li>
  <li>Choisir la période puis <b>Préparer</b> : aperçu des opérations et lots, passages « à
      revoir », taxons sans code Sandre (non exportés) et secondes déjà occupées par une autre
      opération du dispositif (non exportées). <b>Exporter dans STACOMI</b> écrit tout en une
      seule fois : en cas d'erreur, rien n'est écrit.</li>
  <li>Une opération d'une seconde par passage, à l'heure légale. Un poisson seul donne un lot
      (effectif +1, -1, ou 0 si le sens est indéterminé) avec sa taille ; plusieurs poissons du même
      taxon dans la même seconde donnent un lot à l'effectif net et un sous-lot par poisson mesuré.
      Le commentaire du lot reprend la vidéo, l'heure, la confiance et « À REVOIR ».</li>
  <li><b>Tailles</b> : l'aperçu donne, par taxon, les tailles mini et maxi pour repérer une
      erreur de mesure. Il compare aussi la relation taille / pixel du Reader (proche, milieu,
      loin, précision) aux coefficients P, I, L et PRE du dispositif dans STACOMI. Si elles diffèrent, l'export
      demande laquelle garder : <b>Reader</b> remplace les coefficients dans STACOMI,
      <b>STACOMI</b> recalcule les tailles exportées (longueur en pixels × coefficient) sans
      modifier la base du Reader.</li>
  <li>Un passage déjà exporté n'est pas proposé une seconde fois. Si vous le <b>modifiez</b> ou le
      <b>supprimez</b> ensuite, le Reader rappelle l'opération et le lot concernés : faites le
      changement dans STACOMI, puis <b>Marquer comme reporté</b> dans la fenêtre d'export.</li>
</ul>

<h2>Périodes d'arrêt et de maintenance des dispositifs</h2>
<ul>
  <li>Le bouton <b>Arrêt / maintenance</b> du lecteur débute une période à l'heure de l'image
      affichée (modifiable) : type (arrêt ponctuel, maintenance, dysfonctionnement, non connu),
      dispositif concerné (passe et/ou comptage) et commentaire, par exemple « nettoyage de la
      vitre ». Cochez <b>En cours</b> si la fin n'est pas encore visible.</li>
  <li>Tant qu'une période est en cours, un bandeau rouge au-dessus de la vidéo le rappelle ;
      <b>Terminer la période en cours</b> pose la fin à l'heure de l'image. Un bandeau orange
      signale que l'image affichée tombe dans une période terminée.</li>
  <li><b>Toutes les périodes…</b> permet de les corriger ou de les supprimer.</li>
  <li>L'export STACOMI envoie les périodes terminées dans la table des périodes de
      fonctionnement : la période de fonctionnement normal qui la recouvre est découpée
      automatiquement. Une période d'arrêt déjà saisie dans STACOMI sur ces heures bloque l'export
      de la période (signalé dans l'aperçu). Une période modifiée ou supprimée après l'export est
      signalée comme les passages.</li>
  <li>Si rien n'est saisi dans STACOMI juste avant ou juste après l'arrêt, l'export propose de
      le <b>raccrocher</b> aux périodes connues : la dernière période normale est prolongée
      jusqu'au début de l'arrêt (ou une période normale comble le trou après un arrêt), et le
      fonctionnement normal reprend après l'arrêt jusqu'à la période suivante, ou jusqu'à la fin
      de la période exportée. <b>Arrêt seul</b> n'ajoute que l'arrêt. L'aperçu montre les deux.</li>
</ul>

<h2>6. Exporter des médias</h2>
<p>Le bouton <b>Exporter…</b> du lecteur permet d'exporter l'image affichée, la séquence vidéo complète, ou les deux. Le dossier racine est mémorisé et les fichiers peuvent être rangés automatiquement par taxon.</p>

<h2>7. Sauvegarder la base</h2>
<p>Cliquez sur <b>Sauvegarder la base…</b>. La copie est réalisée avec l'API de sauvegarde SQLite puis vérifiée avec <code>PRAGMA integrity_check</code> et <code>PRAGMA foreign_key_check</code>.</p>

<h2>8. En cas de problème</h2>
<p>Ouvrez <b>Aide &gt; Ouvrir le dossier des journaux</b>. Le fichier <code>open-fish-reader.log</code> contient les informations de diagnostic.</p>
"""
