// node customization_app/tests/check_caisse_depense.js — sans site, sans DOM.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const page = { frappe: { pages: { "caisse-journaliere": {} } }, __: (s) => s, flt: (v) => Number(v) || 0 };
vm.runInNewContext(fs.readFileSync(path.join(__dirname,
  "../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"), "utf8"), page);

const depense = "Dépense avec facture", achat = "Facture d'achat";
const articles = '[data-fieldname="zone_articles"]', bls = '[data-fieldname="zone_bls"]';
const article = { item_code: "A", qty: 2, rate: 50, coche: true };
const facture = { analyse_faite: true, assujettie: true, retenue: 0 };
const sur_bl = { analyse_faite: true, bls_cites: [{ numero: "1" }] };
const lu = { ...sur_bl, articles_lus: true, articles: [article] };
let cas = 0;
function verifier(type, etat, motif, cible) {
  const d = { get_value: (champ) => champ === "type_depense" ? type : undefined };
  const resultat = page.rcj_etat_bouton_depense(etat, {
    type, avec_bls: page.rcj_type_avec_bls(d), achat: page.rcj_achat_bl_en_jeu(d, etat),
    montant: 120, tva: 19,
  });
  assert.equal(resultat.bloque, !!motif);
  assert.equal(resultat.cible, cible || "");
  if (motif) assert.match(resultat.raison, motif);
  else assert.equal(resultat.raison, "");
  cas++;
}

verifier("Dépense non facturée", {});
verifier(depense, { bls_chargement: true }, /Analysez/, ".rcj-analyser");
verifier(achat, {}, /Analysez/, ".rcj-analyser");
verifier(depense, { ...facture, bls_chargement: true }, /Recherche des BL/, bls);
verifier(depense, facture, /Seulement dépense.*En partie achat/, articles);
verifier(depense, { ...facture, retenue: 12 }, /Seulement dépense.*En partie achat/, articles);
verifier(depense, { ...facture, choix_stock: "depense" });
verifier(depense, { ...facture, sans_choix_stock: true }); // Correction.
const part = { ...facture, choix_stock: "achat" };
verifier(depense, { ...part, lecture_articles: true }, /Lecture des articles/, articles);
verifier(depense, { ...part, articles: [{ ...article, coche: false }] }, /Cochez au moins/, articles);
verifier(depense, { ...part, articles: [article] });
verifier(depense, { ...part, bls_coches: ["BL"] });

verifier(achat, facture); // Aucun BL en jeu.
verifier(achat, { ...sur_bl, achat_sans_bl: true });
verifier(achat, { ...sur_bl, reproposition: true }, /Recherche des BL/, bls);
verifier(achat, { ...sur_bl, lecture_articles: true }, /Lecture des articles/, articles);
verifier(achat, sur_bl, /Relire/, articles);
verifier(achat, { ...lu, articles: [] }, /Rien à facturer/, bls);
verifier(achat, { ...lu, articles: [{ ...article, item_code: null }] }, /chaque ligne/, articles);
verifier(achat, { ...lu, articles: [{ bl_cle: "1" }], bls: { bls: [{ name: "BL", cles: ["1"] }] } },
  /déjà saisi/, bls); // Le doublon prime sur l'article manquant.
verifier(achat, { ...lu, articles: [{ ...article, rate: 40 }] }, /total recalculé/, ".rcj-art-totaux");
verifier(achat, { ...lu, timbre: 1 });
verifier(achat, lu); // Petit écart signalé au comptable, enregistrement autorisé.
console.log(cas, "cas du bouton de dépense OK");
