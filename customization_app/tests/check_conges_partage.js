// Écrans des congés (31/12/2026) : le report N-1 pris d'abord se lit avant d'envoyer et avant de valider.
// node customization_app/tests/check_conges_partage.js
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const PAGE = path.join(__dirname, "..", "customize_erpnext", "page");
const REPORT = "Report Congé (Vacances) N-1 Valable jusqu'au 31 Mars", VACANCES = "Congé (Vacances)";
const esc = (t) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/'/g, "&#39;").replace(/"/g, "&quot;");
const fr = (d) => String(d).split("-").reverse().join("-");
const ctx = {
    window: {}, console, Map, Date, format_number: (v) => Number(v).toFixed(1),
    __: (t, args) => (args || []).reduce((s, a, i) => s.replace(`{${i}}`, a), t),
    frappe: { pages: { "rh-technicien": {}, "conges-recuperations": {} }, utils: { escape_html: esc }, datetime: { str_to_user: fr }, provide() {} },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(PAGE, "rh_technicien", "rh_technicien.js"), "utf8"), ctx);
const texte = (h) => h.replace(/<[^>]+>/g, " ").replace(/&#39;/g, "'").replace(/\s+/g, " ").trim();
const html = (a, v) => texte(ctx.window.RhTechnicien.apercu_html(a, v));
const types = [{ type: VACANCES, restants: 19.5, detail: [{ type: REPORT, restants: 1.5, jusqu_au: "2027-03-31" }, { type: VACANCES, restants: 18, jusqu_au: "2027-12-31" }] },
    { type: "Congé Sans Solde", restants: null, sans_solde: 1, detail: [] }];

// Salma : un seul jour, sur le report.
let t = html({ types, jours: 1, manque: 0, parts: [{ leave_type: REPORT, jours: 1 }] }, { leave_type: VACANCES, from_date: "2027-01-02", to_date: "2027-01-02" });
assert(t.includes("Vous demandez 1 j."), t);
assert(t.includes("Seront pris sur : 1 j. Report N-1"), t);
assert(t.includes("Report N-1 jusqu’au 31-03-2027 1,5 j."), t);
assert(!t.includes("dimanche"), t);

// Son exemple : 3 jours, 1,5 + 1,5 ; un droit pris en deux morceaux reste une seule ligne.
t = html({ types, jours: 3, manque: 0, parts: [{ leave_type: REPORT, jours: 1 }, { leave_type: REPORT, jours: 0.5 }, { leave_type: VACANCES, jours: 1.5 }] },
    { leave_type: VACANCES, from_date: "2027-01-02", to_date: "2027-01-04" });
assert(t.includes("1,5 j. Report N-1 + 1,5 j. Congé (Vacances)"), t);
assert(t.includes("(dont 1 dimanche)"), t);

// Droits insuffisants : le message du serveur, échappé, et pas de partage.
const brut = ctx.window.RhTechnicien.apercu_html({ types, jours: 25, manque: 5.5, message: "Il manque <5,5> j.", parts: [] }, { leave_type: VACANCES, from_date: "2027-01-02", to_date: "2027-01-26" });
assert(brut.includes("rh-apercu-non") && brut.includes("&lt;5,5&gt;") && !brut.includes("Seront pris"), brut);

// Sans solde : rien à partager.
t = html({ types, jours: 1, manque: 0, parts: [{ leave_type: "Congé Sans Solde", jours: 1 }] }, { leave_type: "Congé Sans Solde", from_date: "2027-01-04", to_date: "2027-01-04" });
assert.strictEqual(t, "Vous demandez 1 j.");

// Valideur : une ligne par droit, une demande simple d'avant inchangée.
const src = fs.readFileSync(path.join(PAGE, "conges_recuperations", "conges_recuperations.js"), "utf8");
const corps = src.slice(src.indexOf("  _parts(d) {"), src.indexOf("  _annuler_absence(name, groupe)"));
const o = vm.runInContext(`(new (class { ${corps} })())`, ctx);
const simple = { leave_type: VACANCES, total_leave_days: 2, solde: 18 };
assert.deepStrictEqual([...o._parts(simple)], [simple]);
const parts = [{ leave_type: REPORT, total_leave_days: 1, solde: 1.5 }, { leave_type: REPORT, total_leave_days: 0.5, solde: 1.5 }, { leave_type: VACANCES, total_leave_days: 1.5, solde: 18 }];
assert.deepStrictEqual([...o._parts({ parts })].map((p) => [p.leave_type, p.total_leave_days, p.solde]), [[REPORT, 1.5, 1.5], [VACANCES, 1.5, 18]]);
assert.strictEqual(parts[0].total_leave_days, 1);      // la réponse du serveur n'est pas modifiée
console.log("check_conges_partage : ok");
