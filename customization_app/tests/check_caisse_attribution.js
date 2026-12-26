// Rendu hors site de la vente, du paiement chez le collègue et du bandeau de direction.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const fichier = require.resolve("../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js");
const page = fs.readFileSync(fichier, "utf8");
const rendu = {};
const esc = s => String(s).replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const contexte = {
  frappe: {
    pages: { "caisse-journaliere": {} }, router: { slug: String },
    datetime: { str_to_user: String }, utils: { escape_html: esc },
  },
  __: (message, args) => message.replace(/\{(\d+)\}/g, (_, i) => args[i]),
  $: id => ({
    empty() { rendu[id] = ""; return this; },
    append(s) { rendu[id] += s; },
    html(s) { rendu[id] = s; },
  }),
};
const rapport = vm.runInNewContext(page.slice(0, page.indexOf("\n}", page.indexOf("class RapportCaisseJournaliere")) + 2)
  + "\nObject.create(RapportCaisseJournaliere.prototype)", contexte);
Object.assign(rapport, { _fmt: String, _link: (dt, name) => { assert.ok(name); return esc(name); } });
const piece = { name: "PE", mode: "Chèque", part: 125, amount: 150, auteur: "B<test>" };
const vente = compte_sous => rapport._order_rows({
  sales_order: "SO", grand_total: 125, total_paid: 125, payments: [],
  paiements_ailleurs: [{ ...piece, compte_sous }],
}, "A");
const html = vente({ caisse: "B<test>" });
assert.match(html.split("rcj-detail")[0], /compté chez B&lt;test&gt;/);
assert.match(html, /payé 125 \/ 125/);
assert.doesNotMatch(html, /<test>|undefined/);
assert.match(vente({ caisse: "C", commande: "SO2" }), /compté chez C · SO2/);
assert.match(vente({ banque: true }), /en banque, hors caisse/);
assert.doesNotMatch(vente({ caisse: null }), /compté chez/);
// Paiement arrivé dans la caisse après son comptage : une étiquette grise, plus de « — » muet.
const ligne = payments => rapport._order_rows({ sales_order: "SO", grand_total: 60, total_paid: 60, payments }, "A")
  .split("rcj-detail")[0];
const apres = ligne([{ name: "PE2", mode: "Espèces", part: 60, amount: 60, hors_comptage: "CLO-<1>" }]);
assert.match(apres, /Espèces 60 · arrivé après le comptage/);
assert.match(apres, /comptage CLO-&lt;1&gt;/);
assert.doesNotMatch(apres, /<td><span class="rcj-empty">—<\/span><\/td>\s*<td style="font-size:11px;">/);
assert.match(ligne([]), /<td><span class="rcj-empty">—<\/span><\/td>\s*<td style="font-size:11px;">/);
assert.doesNotMatch(ligne([{ name: "PE3", mode: "Espèces", part: 60, amount: 60 }]), /arrivé après le comptage/);
rapport._data = { anciens: { paiements: [{ ...piece, vente_collegue: true, saisi_par: "B" }], total: 150 } };
rapport._render_anciens();
assert.match(rendu["#rcj-anciens"], /Total : 150/);
assert.doesNotMatch(rendu["#rcj-anciens"], /rcj-exclure/);
rapport._data.a_verifier = [{ ...piece, motif: "origine <incertaine>" }];
rapport._render_warn_banner();
assert.match(rendu["#rcj-warn-banner"], /À vérifier.*PE.*Chèque 150 DT.*&lt;incertaine&gt;/s);
rapport._data.a_verifier = [];
rapport._render_warn_banner();
assert.equal(rendu["#rcj-warn-banner"], "");
