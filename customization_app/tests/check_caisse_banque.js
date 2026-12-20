// node customization_app/tests/check_caisse_banque.js — sans site, sans DOM.
// La banque d'un règlement de dépense (16/12/2026) : virement / carte → « Payé depuis : Zitouna / BIAT » obligatoire,
// sans défaut, y compris pour les traites émises depuis le 20/12.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const page = {
  frappe: { pages: { "caisse-journaliere": {} } },
  __: (s, a) => String(s).replace(/\{(\d+)\}/g, (m, i) => (a && a[i] !== undefined ? a[i] : m)),
  flt: (v) => Number(v) || 0,
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,
  "../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"), "utf8"), page);
let cas = 0;
const ok = (f) => { f(); cas++; };
// Les objets nés dans le contexte vm n'ont pas le même Object.prototype : comparer leur contenu.
const pareil = (a, b) => assert.deepEqual(JSON.parse(JSON.stringify(a)), b);

// Reconnaître la banque, sous tous ses noms.
ok(() => {
  for (const t of ["BIAT", "biat", "BIAT - Agence Soukra", "Banque Internationale Arabe de Tunisie", "BIAT - A&S"]) {
    assert.equal(page.rcj_banque_societe(t), "BIAT", t);
  }
  for (const t of ["Zitouna", "Banque Zitouna", "STE430127B - Zitouna - A&S", "Zittouna", "بنك الزيتونة"]) {
    assert.equal(page.rcj_banque_societe(t), "Zitouna", t);
  }
  for (const t of ["", null, "Amen Bank", "BT", "BIATX", "Zitouna ou BIAT"]) {
    assert.equal(page.rcj_banque_societe(t), "", String(t));
  }
});

// La règle par mode.
ok(() => {
  assert.match(page.rcj_motif_banque("Virement", ""), /Choisissez la banque d’où part le virement : Zitouna ou BIAT/);
  assert.match(page.rcj_motif_banque("Carte de crédit", null), /le paiement par carte : Zitouna ou BIAT/);
  assert.match(page.rcj_motif_banque("Virement", "Amen Bank"), /inconnue/);
  assert.equal(page.rcj_motif_banque("Virement", "BIAT"), "");
  assert.equal(page.rcj_motif_banque("Carte de crédit", "Zitouna"), "");
  assert.match(page.rcj_motif_banque("Chèque", "Attijari Bank"), /tiré sur Zitouna ou sur la BIAT/);
  assert.equal(page.rcj_motif_banque("Chèque", "Banque Zitouna"), "");
  assert.equal(page.rcj_motif_banque("Chèque", ""), "");             // banque vide : refusée à part
  assert.match(page.rcj_motif_banque("Traite bancaire", "Amen Bank"), /inconnue/);
  assert.equal(page.rcj_motif_banque("Espèces", ""), "");
  assert.equal(page.rcj_motif_banque("Pas payé", ""), "");
});

// Un chèque BIAT devenu virement ne répond pas à la question à sa place.
ok(() => {
  assert.equal(page.rcj_banque_de_ligne({ mode: "Virement", banque: "BIAT" }), "");
  assert.equal(page.rcj_banque_de_ligne({ mode: "Virement", banque: "BIAT", banque_paiement: "Zitouna" }), "Zitouna");
  assert.equal(page.rcj_banque_de_ligne({ mode: "Chèque", banque: "BIAT", banque_paiement: "Zitouna" }), "BIAT");
});

// Le premier obstacle et sa cible (mono-mode, puis fractionné).
ok(() => {
  assert.equal(page.rcj_obstacle_banque(undefined), null);
  pareil(page.rcj_obstacle_banque({ mode: "Virement", banque: "BIAT" }),
    { raison: "Choisissez la banque d’où part le virement : Zitouna ou BIAT.", cible: '[data-fieldname="zone_banque_paiement"]' });
  assert.equal(page.rcj_obstacle_banque({ mode: "Virement", banque_paiement: "BIAT" }), null);
  assert.equal(page.rcj_obstacle_banque({ mode: "Espèces" }), null);
  assert.match(page.rcj_obstacle_banque({ mode: "Traite bancaire", banque: "BIAT" }).raison, /la traite/);
  assert.equal(page.rcj_obstacle_banque({ mode: "Traite bancaire", banque_paiement: "BIAT" }), null);
  assert.equal(page.rcj_obstacle_banque({ mode: "Chèque", banque: "Amen Bank" }).cible, '[data-fieldname="banque"]');
  const lignes = [{ mode: "Espèces", montant: 100 }, { mode: "Virement", montant: 0 },
                  { mode: "Chèque", montant: 50, banque: "Banque Zitouna" }, { mode: "Carte de crédit", montant: 20 }];
  const o = page.rcj_obstacle_banque({ fractionne: true, lignes });
  assert.match(o.raison, /^Règlement 4 : Choisissez la banque d’où part le paiement par carte/);   // la ligne à 0 n'est pas exigée
  assert.equal(o.cible, '.rcj-pay-l[data-i="3"]');
  lignes[3].banque_paiement = "BIAT";
  assert.equal(page.rcj_obstacle_banque({ fractionne: true, lignes }), null);
  assert.equal(page.rcj_obstacle_banque({ fractionne: true, lignes: [{ mode: "Virement", montant: 9 }] },
    (i) => `tr[data-i="${i}"]`).cible, 'tr[data-i="0"]');
});

// Le bouton de la dépense : la banque passe après la facture, et seulement si elle manque.
ok(() => {
  const d = { get_value: () => "Dépense non facturée" };
  const etat = (paiement) => page.rcj_etat_bouton_depense({}, {
    type: "Dépense non facturée", avec_bls: page.rcj_type_avec_bls(d), achat: page.rcj_achat_bl_en_jeu(d, {}),
    montant: 1667, tva: 0, paiement });
  pareil(etat({ mode: "Virement", fractionne: false, banque_paiement: null }),
    { bloque: true, raison: "Choisissez la banque d’où part le virement : Zitouna ou BIAT.",
      cible: '[data-fieldname="zone_banque_paiement"]' });
  assert.equal(etat({ mode: "Virement", fractionne: false, banque_paiement: "BIAT" }).bloque, false);
  assert.equal(etat({ mode: "Espèces", fractionne: false }).bloque, false);
  assert.equal(etat(undefined).bloque, false);
  // La facture d'abord : sans analyse, c'est elle qui est demandée.
  const facture = page.rcj_etat_bouton_depense({}, { type: "Dépense avec facture", avec_bls: false, achat: false,
    montant: 10, tva: 0, paiement: { mode: "Virement" } });
  assert.match(facture.raison, /Analysez/);
});

// Les deux gros boutons : rien de choisi d'avance.
ok(() => {
  const vide = page.rcj_html_choix_banque(null);
  assert.equal((vide.match(/rcj-banque-btn/g) || []).length, 2);
  assert.ok(!vide.includes('aria-pressed="true"'));
  assert.match(vide, /Payé depuis :/);
  assert.match(vide, /min-height:48px/);
  const biat = page.rcj_html_choix_banque("BIAT");
  assert.equal((biat.match(/aria-pressed="true"/g) || []).length, 1);
  assert.match(biat, /data-banque="BIAT" aria-pressed="true"/);
  assert.match(biat, /✓ BIAT/);
  assert.ok(!page.rcj_html_choix_banque(null, true).includes("Payé depuis"));
});

console.log(cas, "groupes de cas « banque du règlement » OK");
