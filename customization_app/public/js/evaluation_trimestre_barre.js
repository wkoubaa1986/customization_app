// Barre « évaluation du trimestre à remplir » (demande du 09/12/2026) : 10 jours avant la fin de chaque trimestre,
// chaque employé qui a une prime — et Néjib pour la direction — la voit en haut de toutes les pages du Desk jusqu'à
// ce qu'il ait rempli son questionnaire (customization_app.evaluation_trimestre). JAUNE, ROUGE les 2 derniers jours.
// L'employé se note de 1 à 10 sur ses 5 comportements et note l'autonomie de 2 collègues tirés au sort ; la
// direction note les 5 comportements de chacun. L'empilement avec les autres barres est fait par reunion_barre.js.
(() => {
  const API = "customization_app.evaluation_trimestre";
  let $b = null;

  const style = `<style id="ev-style">
    .ev-bandeau { position: fixed; top: 0; left: 0; right: 0; z-index: 1035; height: 40px; box-sizing: border-box;
      padding: 0 14px; font-weight: 700; font-size: 14px; display: flex; justify-content: center; align-items: center;
      gap: 10px; white-space: nowrap; overflow: hidden; box-shadow: 0 2px 8px rgba(0,0,0,.2); }
    .ev-bandeau.jaune { background: #facc15; color: #422006; }
    .ev-bandeau.rouge { background: #dc2626; color: #fff; }
    .ev-bandeau .ev-txt { overflow: hidden; text-overflow: ellipsis; }
    .ev-bandeau .ev-bt { border: none; border-radius: 999px; padding: 3px 14px; font-size: 13px; font-weight: 700; cursor: pointer; }
    .ev-bandeau.jaune .ev-bt { background: #422006; color: #fde68a; }
    .ev-bandeau.rouge .ev-bt { background: #fff; color: #b91c1c; }
    .ev-aide { color: var(--text-muted); font-size: 12px; margin: -4px 0 8px; }
    @media (max-width: 768px) { .ev-bandeau { font-size: 12.5px; } .ev-bandeau .ev-fin { display: none; } }
  </style>`;

  const jour = (d) => frappe.datetime.str_to_user(d);
  const NOTES = ["", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10"];

  const ouvrir = (name) => {
    frappe.xcall(`${API}.questionnaire`, { name }).then((q) => {
      const axes = Object.fromEntries(q.axes.map((a) => [a.cle, a]));
      const champs = [], lignes = {};
      const direction = q.role === "Direction";
      champs.push({
        fieldtype: "HTML", fieldname: "intro",
        options: `<p>${direction
          ? `Notez chaque employé de <b>1 à 10</b> sur ses 5 comportements. Votre note d’autonomie compte pour 40 % de la sienne ; la moyenne de vos 5 notes devient la « Note de la direction ».`
          : `Notez-vous de <b>1 à 10</b> sur vos 5 comportements, puis l’<b>autonomie</b> de vos 2 collègues. Vos notes restent anonymes pour eux.`}
          <br><span class="text-muted">À remplir avant le ${jour(q.date_limite)}.</span></p>`,
      });
      q.groupes.forEach((g, i) => {
        const titre = g.lien === "Lui-même" ? "Vous-même" : g.lien === "Collègue" ? `Autonomie de ${g.nom}` : g.nom;
        champs.push({ fieldtype: "Section Break", label: titre, fieldname: `s_${i}` });
        g.lignes.forEach((l, j) => {
          const a = axes[l.axe] || { libelle: l.axe, aide: "" };
          const fn = `n_${i}_${j}`;
          lignes[fn] = l.name;
          champs.push({ fieldtype: "Select", fieldname: fn, label: a.libelle, options: NOTES, reqd: 1,
                        default: l.note ? String(l.note) : "", description: direction && i > 0 ? "" : a.aide });
          if (direction && j === 1) champs.push({ fieldtype: "Column Break", fieldname: `c_${i}` });
        });
      });
      const d = new frappe.ui.Dialog({
        title: `📝 Évaluation du ${q.nom_trimestre} ${q.annee}`,
        size: direction ? "large" : "small",
        fields: champs,
        primary_action_label: "Envoyer",
        primary_action(v) {
          const notes = {};
          Object.entries(lignes).forEach(([fn, ligne]) => { notes[ligne] = v[fn]; });
          frappe.xcall(`${API}.enregistrer`, { name: q.name, notes }).then(() => {
            d.hide();
            frappe.show_alert({ message: "Merci, votre évaluation est envoyée.", indicator: "green" });
            charger();
          });
        },
      });
      d.show();
    });
  };

  const peindre = (q) => {
    if (!q) {
      if ($b) { $b.remove(); $b = null; }
      return;
    }
    if (!document.getElementById("ev-style")) $("head").append(style);
    if (!$b) {
      $b = $(`<div class="ev-bandeau jaune"><span>📝</span><span class="ev-txt"></span><button type="button" class="ev-bt">Remplir</button></div>`).appendTo("body");
    }
    const rouge = q.jours <= 2;
    $b.toggleClass("rouge", rouge).toggleClass("jaune", !rouge);
    const reste = q.jours > 1 ? `encore ${q.jours} jours` : q.jours === 1 ? "dernier jour demain" : "dernier jour";
    $b.find(".ev-txt").html(`Évaluation<span class="ev-fin"> du ${q.nom_trimestre}</span> à remplir<span class="ev-fin"> avant le ${jour(q.date_limite)}</span> · ${reste}`);
    $b.find(".ev-bt").off("click").on("click", () => ouvrir(q.name));
  };

  const charger = () => {
    frappe.xcall(`${API}.a_remplir`).then(peindre).catch(() => {});
  };

  $(document).on("app_ready", () => {
    if (window.frameElement) return;
    if (!frappe.session || frappe.session.user === "Guest") return;
    charger();
    setInterval(charger, 30 * 60000);
    frappe.realtime.on("evaluation_barre", charger);
  });
})();
