// Hors site, avec le code des deux pages et des réponses Frappe simulées.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const lire = (f) => fs.readFileSync(require.resolve("../" + f), "utf8");
const livraison = { name: "BL1", version: "-", client: "<Client>", date: "2026-12-30", commandes: ["C"],
  lignes: [{ name: "L1", maximum: 1.25, item_name: "<Filtre>", item_code: "F", uom: "m", impose: "Magasin",
    image: "/files/F-10%22.jpg" }] };
const retour = { name: "R", commande: "C", date: livraison.date, client: livraison.client, etat: "À régler",
  bl_rendu: "BL1", articles: "<Filtre>", rendu: 100, a_regler: 80, dette_diminuee: 0, avoir: 20, libres: [],
  factures: [{ name: "FAC", numero: "27<55" }], avoirs: [{ journal_entry: "J", montant: 20 }] };
let confirmation, erreur, bandeau, bouton;
const appels = [], reglements = [];
const div = { find() { return this; }, html() {}, remove() {}, first() { return this; },
  on() {}, prependTo() {}, val() { return this; } };
const reponse = { retours: [retour], rappels: ["R"], bureau: false };
const contexte = {
  $: (html) => { bandeau = html; return div; },
  __: (t, args) => t.replace(/\{(\d+)\}/g, (_, i) => args[i]),
  format_currency: (v) => Number(v).toFixed(3) + " DT", flt: Number,
  frappe: {
    pages: { "stock-entrepots": {} }, model: { can_read: () => false },
    utils: { get_form_link: (_, nom) => "/app/" + nom, escape_html: (v) => String(v).replaceAll("<", "&lt;") },
    user: { has_role: () => false },
    datetime: { str_to_user: String, get_today: () => "2026-12-30" },
    ui: { form: { on() {} } }, provide(nom) { contexte[nom] = contexte[nom] || {}; },
    confirm(...args) { confirmation = args; }, show_alert() {}, msgprint(s) { erreur = s; },
    call({ method, args, callback }) {
      if (method.endsWith("retours_de_la_commande")) return callback({ message: reponse });
      appels.push({ method, args });
      return Promise.resolve({ message: { name: "R", journal_entry: "J2" } });
    },
  },
};
const page = vm.runInNewContext(lire("customize_erpnext/page/stock_entrepots/stock_entrepots.js") +
  "\nObject.create(StockEntrepots.prototype)", contexte);
vm.runInNewContext(lire("public/js/reglement_retour.js"), contexte);
vm.runInNewContext(lire("public/js/sales_order_avoir.js"), contexte);
const fenetre = contexte.aqua.regler_retour.interne;
contexte.aqua.regler_retour = (options) => reglements.push(options);
page.ctx = { bureau: false, recevoir: true };
page.$r = div;
page.quitterLivraison = page.ouvrirRetours = page.chargerSuivi = () => {};
const frm = { layout: { wrapper: div }, reload_doc() {}, doc: { name: "C", customer: livraison.client,
  items: [{ item_code: "F", item_name: "<Filtre>", qty: 2, rate: 10 }] },
  add_custom_button(label, action) { bouton = action; } };

async function verifier() {
  const html = page.carteLivraison(livraison, 0);
  assert.match(html, /Choisir les articles/);
  assert.match(html, /src="\/files\/F-10%22\.jpg"/);
  assert.doesNotMatch(html, /<Client>|<Filtre>/);
  for (const [cas, lien] of [[{ brouillon: "D" }, "brouillon"], [{ echange: true }, "fiche du BL"], [{ colis: true }, "Retour reçu"]]) {
    const carte = page.carteLivraison({ ...livraison, ...cas }, 0);
    assert.ok(carte.includes(lien));
    assert.doesNotMatch(carte, /data-livraison=/);
  }
  page.resumerRetour(livraison, [{ article: livraison.lignes[0], qty: 2 }], "Autre", "");
  assert.ok(erreur && !confirmation);
  page.resumerRetour(livraison, [{ article: livraison.lignes[0], qty: 0.125 }], "Autre", "<Note>");
  assert.equal(confirmation[3], "Valider le retour");
  assert.match(confirmation[0], /0,125 m.*Magasin/);
  assert.match(confirmation[0], /src="\/files\/F-10%22\.jpg"/);
  assert.doesNotMatch(confirmation[0], /<Note>|<Client>|<Filtre>|Autre/);
  assert.match(confirmation[0], /réglé ensuite, par un autre employé/);
  await Promise.all([confirmation[1](), confirmation[1]()]);
  assert.equal(appels.length, 1);
  assert.equal(appels[0].method, "customization_app.retours_magasin.valider");
  assert.equal(JSON.stringify(appels[0].args.lignes), '[{"dn_detail":"L1","qty":0.125}]');
  assert.equal(appels[0].args.version, "-");
  assert.equal(reglements.length, 0);                      // Hedi reçoit, il ne règle pas

  // Sans le droit de régler : le montant se lit, aucun geste.
  contexte.rappeler_retours_sans_avoir(frm);
  assert.match(bandeau, /À régler.*80.000 DT/s);
  assert.doesNotMatch(bandeau, /so-retour-creer/);
  assert.equal(bouton, undefined);
  assert.doesNotMatch(page.carteRetour(retour, 0), /data-regler=|<Client>|<Filtre>|27<55/);
  page.reglerRetour(retour);
  assert.equal(reglements.length, 0);

  // Avec le droit : la commande et Stock ouvrent la même fenêtre.
  reponse.bureau = page.ctx.bureau = true;
  contexte.rappeler_retours_sans_avoir(frm);
  assert.match(bandeau, /so-retour-creer/);
  bouton();
  assert.equal(reglements[0].commande, "C");
  assert.equal(reglements[0].bl_retour, undefined);
  const carte = page.carteRetour(retour, 0);
  assert.match(carte, /À régler · 80,000 DT/);
  assert.match(carte, /Avoir de <b>20,000 DT/);
  assert.match(carte, /Écriture · J · 20,000 DT/);         // sans droit comptable : le numéro, pas le lien
  assert.match(carte, /Facture 27&lt;55 : à signaler au comptable/);
  assert.match(carte, /data-regler=/);
  contexte.frappe.model.can_read = () => true;
  assert.match(page.carteRetour(retour, 0), /href="\/app\/J"/);
  assert.match(page.carteRetour({ ...retour, dette_diminuee: 50 }, 0), /Dette diminuée de <b>50,000 DT/);
  // Vente payée par un chèque pas encore encaissé : le reste dû se voit, sans bouton tant que l'argent n'est pas là.
  assert.match(page.carteRetour({ ...retour, attend: 40 }, 0), /À régler · .*Puis <b>40,000 DT<\/b> à l’encaissement/s);
  const attente = page.carteRetour({ ...retour, etat: "Attend l’encaissement", a_regler: 0, attend: 40 }, 0);
  assert.match(attente, /Attend l’encaissement · 40,000 DT.*à régler dès l’encaissement/s);
  assert.doesNotMatch(attente, /data-regler=/);
  const verifie = (v) => page.carteRetour({ ...retour, verification: v }, 0);
  assert.match(verifie({ etat: "À vérifier" }), /à vérifier par le magasinier/);
  assert.match(verifie({ etat: "Conforme", par: "<H>" }), /vérifiés par &lt;H>/);
  assert.match(verifie({ etat: "Écart", par: "H", note: "<b>1 fêlé" }), /Écart relevé par H.*&lt;b>1 fêlé/s);
  for (const etat of ["Réglé", "Rien à rendre", "Avant le suivi"]) {
    assert.doesNotMatch(page.carteRetour({ ...retour, etat }, 0), /data-regler=/);
    page.reglerRetour({ ...retour, etat });
  }
  assert.equal(reglements.length, 1);
  // Après « Faire un retour » : un seul retour à régler s'ouvre ; un BL de deux commandes reste dans la liste.
  for (const [retours, ouvertes] of [[[retour], 2], [[retour, { ...retour, commande: "D" }], 2]]) {
    page.retours = retours;
    page.resumerRetour(livraison, [{ article: livraison.lignes[0], qty: 1 }], "Autre", "");
    assert.match(confirmation[0], /Vous réglez le client juste après/);
    await confirmation[1]();
    assert.equal(reglements.length, ouvertes);
  }
  assert.equal(reglements[1].bl_retour, "R");

  // La fenêtre : ce qui part au serveur, et rien tant que le choix n'est pas complet.
  const ctx = { commande: "C" }, base = { raison: "retour", source: "nouveau", lignes: [{ dn_detail: "L1", qty: 1 }], montant: null };
  const args = (c) => JSON.stringify(fenetre.demande(ctx, { ...base, ...c }));
  assert.equal(args({}), '{"sales_order":"C","lignes":[{"dn_detail":"L1","qty":1}]}');
  assert.equal(args({ montant: 5 }), '{"sales_order":"C","montant":5,"lignes":[{"dn_detail":"L1","qty":1}]}');
  assert.equal(args({ source: "R" }), '{"sales_order":"C","bl_retour":"R"}');
  assert.equal(args({ raison: "sans", montant: 5 }), '{"sales_order":"C","montant":5}');
  for (const c of [{ lignes: [] }, { source: "" }, { raison: "" }, { montant: 0 }, { montant: NaN }, { raison: "sans" }]) {
    assert.equal(args(c), "null");
  }
  const [article] = livraison.lignes;
  assert.equal(fenetre.erreur_quantite(article, 1.25), "");
  for (const [l, qty] of [[article, 0], [article, NaN], [article, 1.3], [{ ...article, ensemble: true }, 0.5]]) {
    assert.ok(fenetre.erreur_quantite(l, qty));
  }
  const html_articles = fenetre.articles_html({ recevoir: true, livraisons: [{ ...livraison, motif_refus: "<Refus>" }] });
  assert.match(html_articles, /&lt;Refus>.*disabled.*F-10%22/s);
  assert.doesNotMatch(html_articles, /<Refus>|<Filtre>/);
  assert.match(fenetre.articles_html({ recevoir: false, livraisons: [livraison] }), /Le magasin enregistre d’abord/);
  const effet = { dettes: [{ document: "<C>", date: "2026-12-30", avant: 60, apres: 0, cette_vente: true },
    { document: "F", commande: "D2", date: "2026-11-30", avant: 9, apres: 8, cette_vente: true }],
    dette_diminuee: 60, avoir: 40, factures: retour.factures };
  assert.match(fenetre.apercu_html(effet), /diminue de.*60,000.*60,000 DT → <b>0,000.*prochaine commande.*40,000.*27&lt;55/s);
  assert.doesNotMatch(fenetre.apercu_html(effet), /<C>/);
  assert.match(fenetre.apercu_html(effet, "<C>"), /&lt;C> · 2026-12-30 · cette vente.*D2 · 2026-11-30 · même facture/s);
  assert.match(fenetre.apercu_html({ ...effet, dette_diminuee: 0, avoir: 0, raison: "Rien <n’a> été payé" }), /Rien à rendre au client.*Rien &lt;n’a> été payé/s);
  const rien = { ...effet, dette_diminuee: 0, avoir: 0, raison: "" };
  assert.match(fenetre.apercu_html(rien, "C", true), /articles rentrent en stock/);     // le stock seul reste possible
  assert.doesNotMatch(fenetre.apercu_html(rien, "C", false), /articles rentrent en stock/);
  assert.match(fenetre.apercu_html({ ...effet, avoir: 0, attend: 40 }), /60,000.*Pas encore d’avoir.*40,000 DT<\/b> attendent l’encaissement/s);
  assert.doesNotMatch(fenetre.apercu_html(effet), /encaissement/);
  assert.match(fenetre.apercu_html({ ...rien, attend: 100 }, "C", true), /pas encore encaissé.*100,000 DT.*dès l’encaissement.*articles rentrent en stock/s);
  assert.equal(fenetre.libelle_bouton(base, effet), "Valider le retour, diminuer la dette et créer l’avoir");
  assert.equal(fenetre.libelle_bouton({ ...base, source: "R" }, { ...effet, dette_diminuee: 0 }), "Créer l’avoir");
  console.log("OK · recherche, renvois, récapitulatif, double clic, rôles, et une seule fenêtre de règlement pour les deux écrans");
}
verifier().catch((e) => { console.error(e); process.exitCode = 1; });
