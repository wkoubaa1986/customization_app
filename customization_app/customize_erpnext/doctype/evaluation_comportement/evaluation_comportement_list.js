// Liste des questionnaires de fin de trimestre (evaluation_trimestre.py) : la direction y voit les résultats et peut
// ouvrir l'évaluation sans attendre J-10.
frappe.listview_settings["Evaluation Comportement"] = {
  onload(listview) {
    const API = "customization_app.evaluation_trimestre";
    const esc = frappe.utils.escape_html;
    const courant = () => {
      const d = frappe.datetime.str_to_obj(frappe.datetime.get_today());
      return { annee: d.getFullYear(), trimestre: `Q${Math.floor(d.getMonth() / 3) + 1}` };
    };
    const n10 = (x) => (x == null ? "—" : String(x).replace(".", ","));
    const choisir = (titre, suite) => {
      const c = courant();
      frappe.prompt([
        { fieldname: "annee", fieldtype: "Int", label: "Année", default: c.annee, reqd: 1 },
        { fieldname: "trimestre", fieldtype: "Select", label: "Trimestre", options: ["Q1", "Q2", "Q3", "Q4"], default: c.trimestre, reqd: 1 },
      ], suite, titre, "Continuer");
    };

    listview.page.add_inner_button("📊 Résultats", () => choisir("Résultats de l’évaluation", (v) => {
      frappe.xcall(`${API}.resultats`, v).then((r) => {
        const axes = r.axes.filter((a) => a.cle !== "autonomie");
        const lignes = r.employes.map((e) => {
          const a = e.autonomie, d = e.direction;
          const parts = a ? [
            a.parts.direction != null ? `Néjib ${n10(a.parts.direction)}` : "Néjib —",
            a.parts.soi != null ? `lui ${n10(a.parts.soi)}` : "lui —",
            `collègues ${e.notes_collegues.map((c) => `${esc(c.par)} ${c.note || "—"}`).join(", ") || "—"}`,
          ].join(" · ") : "aucune note reçue";
          const auto = axes.map((x) => `${esc(x.libelle)} ${e.auto[x.cle] || "—"}`).join(" · ");
          return `<tr><td><b>${esc(e.nom || e.employee)}</b></td>
            <td class="text-right"><b>${a ? n10(a.note) : "—"}</b>/10<div class="small text-muted">${parts}</div></td>
            <td class="text-right"><b>${d ? n10(d.note) : "—"}</b>/10</td>
            <td class="small">${auto}</td></tr>`;
        }).join("");
        const qs = r.questionnaires.map((q) => `${esc(q.evaluateur)} (${esc(q.role)}) : ${esc(q.statut)}`).join(" · ");
        const html = r.employes.length ? `
          <p class="text-muted">${esc(r.nom_trimestre)} ${r.annee} · ouvert le ${frappe.datetime.str_to_user(r.ouverture)}, jusqu’au ${frappe.datetime.str_to_user(r.date_limite)}.
            Autonomie = 40 % Néjib + 20 % lui-même + 40 % ses 2 collègues (part manquante répartie sur les autres).</p>
          <table class="table table-bordered table-sm"><thead><tr><th>Employé</th><th class="text-right">Autonomie</th>
            <th class="text-right">Note de la direction</th><th>Il se note (affiché seulement)</th></tr></thead><tbody>${lignes}</tbody></table>
          <p class="small">${qs}</p>`
          : `<p>Aucune évaluation pour ce trimestre.</p>`;
        const dlg = new frappe.ui.Dialog({ title: `📊 Évaluation — ${r.nom_trimestre} ${r.annee}`, size: "extra-large",
          fields: [{ fieldtype: "HTML", fieldname: "h", options: html }] });
        dlg.show();
      });
    }));

    if (frappe.user.has_role("System Manager")) {
      listview.page.add_inner_button("▶ Ouvrir maintenant", () => choisir("Ouvrir l’évaluation sans attendre J-10", (v) => {
        frappe.xcall(`${API}.ouvrir_maintenant`, v).then((r) => {
          frappe.show_alert({ message: r.crees ? `${r.crees} questionnaires créés, les alertes sont parties.` : "Cette évaluation est déjà ouverte.", indicator: r.crees ? "green" : "orange" });
          listview.refresh();
        });
      }));
    }
  },
};
