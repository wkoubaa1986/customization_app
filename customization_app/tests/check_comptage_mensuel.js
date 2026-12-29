// Depuis le dépôt de l’application, node customization_app/tests/check_comptage_mensuel.js
// DOM local et jQuery du bench, sans site ni réseau.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
function fenetreLocale() {
  const paths = [path.resolve(__dirname, "../../../raven")];
  try {
    const domino = require(require.resolve("@mixmark-io/domino", {paths}));
    return domino.createWindow("<!doctype html><body></body>", "http://localhost/");
  } catch (e) {
    if (e.code !== "MODULE_NOT_FOUND") throw e;
  }
  // Les versions récentes de Raven fournissent xmldom sans Domino. Compléter
  // les quelques interfaces de navigateur utilisées par jQuery dans ce parcours.
  const {DOMParser, Element, Node} = require(require.resolve("@xmldom/xmldom", {paths}));
  function page(html = "") {
    const doc = new DOMParser().parseFromString("<html><body>" + html + "</body></html>", "text/html");
    doc.body = doc.getElementsByTagName("body")[0];
    return doc;
  }
  const document = page();
  document.implementation.createHTMLDocument = () => page();
  const evenements = new WeakMap();
  for (const methode of ["addEventListener", "removeEventListener", "dispatchEvent"]) {
    Node.prototype[methode] = function (...args) {
      if (!evenements.has(this)) evenements.set(this, new EventTarget());
      return evenements.get(this)[methode](...args);
    };
  }
  Object.defineProperties(Element.prototype, {
    style: {get() { return this._style ??= {display:""}; }},
    innerHTML: {set(html) {
      this.textContent = "";
      // jQuery accepte aussi une balise ouvrante isolée.
      const body = page(html.replace(/^<([^>]+)>$/, "<$1/>")).body;
      for (const n of Array.from(body.childNodes)) this.appendChild(document.importNode(n, true));
    }}
  });
  return document.defaultView = Object.assign(new EventTarget(), {
    document, Event, HTMLElement:Element, setTimeout, clearTimeout, location:{href:"http://localhost/"},
    getComputedStyle:node => ({getPropertyValue:k => node.style[k] || ""})
  });
}
const window = fenetreLocale();
const $ = require("../../../frappe/node_modules/jquery")(window);
const attendre = () => new Promise(resolve => setImmediate(resolve));
const source = fs.readFileSync(path.join(__dirname, "../customize_erpnext/page/comptage_mensuel/comptage_mensuel.js"), "utf8");
const app = {}, appels = [], alertes = [], wrapper = {};
const donnees = {
  nom:"Compteur", nom_validateur:"Validateur", type_comptage:"Trimestriel", objectif:70,
  magasin:["A","B"], hall:[], accessoires:[], emplacements_complets:true,
  entrepot_defectueux:"Cassé", entrepot_hall:"Hall", statut:"À compter",
  droits:{compteur:true}, version:"v1", lignes:[
    {code:"X", libelle:"Filtre", zone:"A", entrepot:"Mag", unite:"u", negatif:true},
    {code:"X", libelle:"Filtre", zone:"B", entrepot:"Mag", unite:"u"},
    {code:"Y", libelle:"Tube", zone:"Cassé", entrepot:"Cassé", unite:"m", defectueux:true},
  ],
};
// Les DOM locaux ne simulent ni la sélection native du navigateur ni le défilement.
$.valHooks.select = {set: (el, value) => Object.defineProperty(el, "value", {value, configurable:true})};
window.HTMLElement.prototype.scrollIntoView = () => {};
let suspendre, liberer, coupure;
const frappe = {
  pages:{"comptage-mensuel":app}, ui:{make_app_page:() => ({main:window.document.body})},
  datetime:{str_to_user:s => s}, utils:{get_form_link:(type, n) => "/app/" + type + "/" + n},
  msgprint:msg => alertes.push(msg),
  call:async ({method,args,freeze}) => {
    if (method.endsWith(".consulter")) return {message:structuredClone(donnees)};
    assert.ok(method.endsWith(".enregistrer"));
    appels.push({...structuredClone(args),freeze});
    if (suspendre) {
      suspendre = false;
      await new Promise(resolve => {liberer = resolve;});
    }
    if (coupure) throw Error("Échec simulé");
    assert.equal(args.version, donnees.version);
    const le = "2026-12-23 09:41:00.001", quantites = {};
    for (const [i,v] of Object.entries(args.quantites)) {
      quantites[i] = v === "" ? null : Number(Number(v).toFixed(6));
      Object.assign(donnees.lignes[i], {compte:quantites[i], compte_le:le});
    }
    for (const [i,v] of Object.entries(args.observations || {})) {
      Object.assign(donnees.lignes[i], {observation:v, observation_le:le});
    }
    if (args.soumettre) donnees.statut = "À valider";
    donnees.version = "v" + (Number(donnees.version.slice(1)) + 1);
    return {message:{version:donnees.version, statut:donnees.statut, le, quantites}};
  }
};
vm.runInNewContext(source, {frappe, window, document:window.document, $, URLSearchParams, crypto:require("node:crypto").webcrypto});
app.on_page_load(wrapper);
async function ouvrir() {
  frappe.route_options = {fiche:"test-2026-12"};
  await app.on_page_show(wrapper);
  assert.equal($(".cm-row").length, 3);
}
const avertit = () => !window.dispatchEvent(new window.Event("beforeunload", {cancelable:true}));
const bouton = titre => $("button").filter((_, el) => el.textContent === titre);
function cliquer(titre) {
  const cible = bouton(titre);
  assert.equal(cible.length, 1, titre);
  cible.trigger("click");
}
function saisir(input, texte, entree = false) {
  input.val(texte).trigger("input");
  if (entree) {
    // Le DOM local n’émet pas blur spontanément.
    Object.defineProperty(input[0], "blur", {configurable:true, value() {this.dispatchEvent(new window.Event("blur"));}});
    input.trigger($.Event("keydown", {key:"Enter"}));
  } else input.triggerHandler("blur");
}

async function compteur() {
  await ouvrir();
  assert.doesNotMatch($(".cm-progress").text(), /valeur|%|DT/);
  assert.equal(bouton("Enregistrer la saisie").length + bouton("Mouvements ou inventaires").length, 0);
  assert.ok(!$("body").text().includes("NaN"));
  const q = i => $(".cm-qty input").eq(i);
  suspendre = true;
  saisir(q(0), "12", true);
  assert.ok(avertit());
  assert.equal($(".cm-qty .cm-etat").first().text(), "Enregistrement…");
  saisir(q(0), "10");
  saisir(q(1), "4");
  assert.equal(appels.length, 1);
  liberer();
  await attendre();
  assert.equal($(".cm-qty .cm-etat").eq(1).text(), "Enregistré à 09:41");
  assert.deepEqual(appels.map(r => r.version), ["v1", "v2", "v3"]);
  assert.deepEqual(appels.map(r => r.quantites), [{"0":"12"}, {"0":"10"}, {"1":"4"}]);
  assert.ok(!appels.some(r => r.freeze));
  assert.equal(new Set(appels.map(r => r.id_envoi)).size, 3);
  assert.equal(q(0).val(), "10");
  assert.ok(!avertit());
  saisir(q(0), "1,1234567");
  await attendre();
  assert.equal(q(0).val(), "1.123457");
  saisir(q(0), "");
  await attendre();
  assert.deepEqual(appels.at(-1).quantites, {"0":""});
  cliquer("À saisir");
  assert.equal($(".cm-row").length, 2);
  saisir(q(0), "0");
  await attendre();
  cliquer("Tout");
  assert.equal(q(0).val(), "0");
  saisir($("textarea"), "À contrôler", true);
  await attendre();
  assert.equal($(".cm-observation .cm-etat").text(), "Enregistré à 09:41");
  assert.deepEqual(appels.at(-1).observations, {"0":"À contrôler"});

  const avant = appels.length;
  for (const invalide of ["-", "1.2.3", "-5"]) {
    saisir(q(2), invalide);
    assert.equal($(".cm-qty .cm-erreur").length, 1);
  }
  assert.equal(appels.length, avant);
  coupure = true;
  saisir(q(2), "1,25");
  await attendre();
  assert.equal($(".cm-qty .cm-erreur").text(), "Non enregistré");
  assert.ok(avertit());
  cliquer("Hall");
  await app.on_page_show(wrapper);
  cliquer("Soumettre pour validation");
  await attendre();
  assert.equal(alertes.length, 1);
  assert.ok(!appels.some(a => a.soumettre));
  cliquer("Tout");
  assert.equal(q(2).val(), "1,25");
  coupure = false;
  const retry = $(".cm-qty button").last();
  assert.notEqual(retry.css("display"), "none");
  retry.trigger("click");
  await attendre();
  assert.equal($(".cm-qty .cm-etat").last().text(), "Enregistré à 09:41");
  const [tentative, reprise] = appels.slice(-2);
  assert.deepEqual(tentative, reprise);
  assert.deepEqual(reprise.quantites, {"2":"1.25"});
  assert.ok(!avertit());

  suspendre = true;
  saisir(q(1), "7");
  cliquer("Soumettre pour validation");
  assert.equal(appels.at(-1).quantites[1], "7");
  assert.ok(!appels.some(a => a.soumettre));
  liberer();
  await attendre();
  assert.equal($(".cm-title .cm-badge").text(), "À valider");
  assert.equal(appels.at(-1).soumettre, 1);
  assert.deepEqual(appels.at(-1).quantites, {});
  assert.equal($(".cm-qty input, .cm-mouvements, .cm-historique").length, 0);
}

async function validateur() {
  donnees.droits = {validateur:true};
  donnees.statut = "À compter";
  donnees.suivi_articles = [];
  donnees.avancement_valeur = {saisie:121114.028, total:271498.943, pourcentage:44.6};
  donnees.lignes[1].compte = null;
  await ouvrir();
  assert.equal($(".cm-progress strong").text().replace(/\s/g," "),
    "2 / 3 emplacements saisis · 44,6 % de la valeur (121 114 sur 271 499 DT)");
  donnees.statut = "À valider";
  donnees.avancement_valeur = {saisie:271498.943, total:271498.943, pourcentage:100};
  const debut = "2026-12-23 09:40:00", fin = "2026-12-23 09:52:00";
  Object.assign(donnees.lignes[0], {compte:6, compte_le:fin, negatif:{depot:-1, zone:-1, le:"2026-12-20"},
    saisies:[{le:debut, compte:12, par:"test"}, {le:fin, compte:6, par:"test"}]});
  Object.assign(donnees.lignes[1], {compte:4, compte_le:debut, saisies:[{le:debut, compte:4}]});
  Object.assign(donnees.lignes[2], {compte:3, compte_le:debut, saisies:[{le:debut, compte:3}]});
  donnees.suivi_articles = [
    {code:"X", entrepot:"Mag", depuis:fin, total:10, variation:-2, a_trouver:8, minimum:8, maximum:11,
     mouvements:[{type:"Delivery Note", libelle:"Bon de livraison · Client test", numero:"BL-1",
       le:"2026-12-23 10:15:00", quantite:-2}],
     pendant:[{type:"Stock Entry", libelle:"Mouvement de stock · Reconditionnement", numero:"ENT-1",
       le:"2026-12-23 09:43:00", quantite:3, zones_avant:["B"], zones_apres:["A"]}]},
    {code:"Y", entrepot:"Cassé", depuis:debut, total:3, variation:0, a_trouver:3, mouvements:[], pendant:[]}
  ];
  await ouvrir();
  assert.equal($(".cm-qty input").length, 0);
  assert.match($(".cm-progress strong").text(), /3 \/ 3 emplacements saisis · 100 % de la valeur/);
  cliquer("Mouvements ou inventaires");
  assert.equal($(".cm-row").length, 2);
  assert.equal($(".cm-historique summary").text(), "12 · 2026-12-23 à 09:40:00 → 6 · 2026-12-23 à 09:52:00");
  const suivi = $(".cm-mouvements");
  assert.equal(suivi.length, 1);
  assert.equal(suivi.find("details[open]").length, 0);
  assert.match(suivi.text(), /Fin du comptage de l’article le .*09:52:00.*Compté 10 u.*10:15:00.*Bon de livraison · Client test.*-2 u.*= À trouver/);
  assert.match(suivi.text(), /Comptage · B.*4 u.*Reconditionnement.*\+3 u.*Comptage · A.*6 u.*Bon de livraison/);
  assert.match(suivi.text(), /3 u entrées au dépôt après le comptage de B et avant celui de A.*ne sait pas dans quelle zone elles ont été rangées : c’est la somme de B \+ A qui doit être égale à la quantité à trouver/);
  assert.doesNotMatch(suivi.text(), /déjà comptée|comptée après|Si elles/);
  assert.doesNotMatch(suivi.text(), /Stock Entry|Delivery Note/);
  assert.equal(suivi.find(".cm-verdict").text(), "= À trouver maintenant au dépôt · entre 8 et 11 u");
  assert.equal(suivi.find("a").first().attr("href"), "/app/Stock Entry/ENT-1");
  assert.equal(suivi.find("a").last().attr("href"), "/app/Delivery Note/BL-1");
  donnees.suivi_articles[0].pendant = [];
  donnees.suivi_articles[0].maximum = 8;
  cliquer("Actualiser les mouvements");
  await attendre();
  assert.equal($(".cm-row").length, 2);
  cliquer("Magasin");
  $(".cm-zone-select").val("B").trigger("change");
  assert.equal($(".cm-row").length, 1);
  assert.ok($(".cm-mouvements").text().includes("À trouver maintenant au dépôt · 8 u"));
}

async function inventaires() {
  const s = donnees.suivi_articles[0];
  const correction = {numero:"REC-1", le:"2026-12-23 09:44:00", par:"Test", avant:11, apres:10,
    pendant:true, inventaire:"INV-1", recomptage:true, minimum:10, maximum:10, concorde:true};
  Object.assign(s, {mouvements:[], variation:0, a_trouver:10, minimum:10, maximum:10, inventaires:[correction]});
  donnees.acces_inventaires = true;
  await ouvrir();
  cliquer("Mouvements ou inventaires");
  assert.equal($(".cm-row").length, 2);
  assert.equal($(".cm-calcul, .cm-inventaire[open]").length, 0);
  assert.equal($(".cm-verdict").text(), "= À trouver maintenant au dépôt · 10 u");
  assert.match($(".cm-inventaire").text(), /pendant le comptage.*fixé à 10 \(il était à 11\).*09:44:00 · par Test.*concorde/);
  assert.equal($(".cm-inventaire a").attr("href"), "/app/Stock Reconciliation/REC-1");
  let route;
  frappe.set_route = (...args) => {route = args;};
  cliquer("Inventaire Magasin INV-1 · Recomptage des écarts");
  assert.equal(route[0], "stock-entrepots");
  assert.equal(route[1].inventaire, "INV-1");
  donnees.acces_inventaires = false;
  Object.assign(correction, {pendant:false, le:"2026-12-23 10:00:00", apres:0, concorde:false});
  await ouvrir();
  assert.equal($(".cm-inventaire button").length, 0);
  assert.match($(".cm-inventaire").text(), /après le comptage.*fixé à 0.*À vérifier.*ne concorde pas/);
  assert.equal($(".cm-inventaire .cm-piece strong").length, 0);
  assert.doesNotMatch($(".cm-inventaire").text(), /Stock Reconciliation/);
  assert.equal($(".cm-verdict").first().text(), "= À trouver maintenant au dépôt · 10 u");
  Object.assign(correction, {apres:9, minimum:7, maximum:10, concorde:null});
  s.pendant = [-2, -1].map((quantite, i) => ({quantite, type:"Stock Entry", libelle:"Mouvement de stock",
    numero:"STE-" + i, le:"2026-12-23 09:45:00", zones_avant:["B"], zones_apres:["A"]}));
  s.minimum = 7;
  await ouvrir();
  assert.match($(".cm-inventaire").text(), /dans la fourchette.*entre 7 et 10 u/);
  assert.equal($(".cm-calcul .cm-piece").length, 4);
  assert.equal($(".cm-calcul .cm-compte").length, 2);
  assert.equal($(".cm-calcul .cm-piece.cm-pendant").length, 2);       // les mouvements passés entre deux zones, en rouge
  assert.match($(".cm-calcul .cm-piece.cm-pendant").text(), /-2 u.*-1 u/);
  assert.match($(".cm-lecture").text(), /3 u sorties du dépôt après le comptage de B et avant celui de A.*ne sait pas dans quelle zone elles ont été prises : c’est la somme de B \+ A qui doit être égale à la quantité à trouver/);
  assert.match($(".cm-verdict").first().text(), /entre 7 et 10 u/);
  assert.doesNotMatch($(".cm-inventaire").text(), /concorde/);
  donnees.avancement_valeur = {saisie:0, total:0, pourcentage:null};
  await ouvrir();
  assert.match($(".cm-progress").text(), /Aucune valeur attendue/);
}

compteur().then(validateur).then(inventaires).then(() => console.log("Comptage · parcours compteur et validateur réussis hors ligne"));
