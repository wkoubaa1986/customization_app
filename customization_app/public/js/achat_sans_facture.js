// Commande d'achat : bouton « Achat sans facture » (30/11/2026).
//
// Une commande reçue pour laquelle aucune facture fournisseur ne viendra restait « à facturer » pour toujours, et
// l'assistant Stock & achats la rappelait, elle et sa réception. Le bouton la marque et la ferme, avec ses
// réceptions ; « Remettre à facturer » défait. Le serveur contrôle et tranche (achat_sans_facture.py).

frappe.ui.form.on("Purchase Order", {
  refresh(frm) {
    const API = "customization_app.achat_sans_facture.";
    if (frm.doc.docstatus !== 1 || !frm.fields_dict.custom_achat_sans_facture) return;
    if (frm.doc.custom_achat_sans_facture) {
      frm.dashboard.set_headline_alert("🧾 <b>Achat sans facture</b> : aucune facture fournisseur n’est attendue. Cette commande et ses réceptions ne sont plus à facturer.", "blue");
      frm.add_custom_button("↩ Remettre à facturer", () => {
        frappe.confirm("Retirer « Achat sans facture » ?<br>La commande et les réceptions fermées avec elle redeviennent <b>à facturer</b>, et l’assistant les rappellera de nouveau.", async () => {
          await frappe.call({ method: API + "remettre", args: { commande: frm.doc.name }, freeze: true });
          frappe.show_alert({ message: "La commande est de nouveau à facturer.", indicator: "orange" }, 6);
          frm.reload_doc();
        });
      });
      return;
    }
    if (frm.doc.status === "Closed" || flt(frm.doc.per_billed) >= 100 || !frm.perm[0] || !frm.perm[0].write) return;
    // Retour du 30/11/2026 (« je ne l'ai pas vu, le bouton ? ») : gris comme ses voisins, il passait inaperçu.
    const $bouton = frm.add_custom_button("🧾 Achat sans facture", async () => {
      const a = (await frappe.call({ method: API + "apercu", args: { commande: frm.doc.name } })).message;
      if (!a.possible) { frappe.msgprint({ title: "Achat sans facture", indicator: "orange", message: frappe.utils.escape_html(a.motif) }); return; }
      const esc = frappe.utils.escape_html;
      const d = new frappe.ui.Dialog({
        title: "🧾 Achat sans facture",
        fields: [
          { fieldtype: "HTML", fieldname: "quoi", options: `<p>Aucune facture ne viendra pour la commande <b>${esc(frm.doc.name)}</b>${a.fournisseur ? " — " + esc(a.fournisseur) : ""} ?</p>
            <ul style="padding-left:18px">
              <li>La commande est marquée <b>Achat sans facture</b> et <b>fermée</b>.</li>
              <li>${a.a_fermer.length ? "Fermée avec elle : " + a.a_fermer.map((n) => "<b>" + esc(n) + "</b>").join(", ") + "." : "Aucune réception à fermer."}</li>
              ${a.laissees.length ? "<li>Laissée(s) telle(s) quelle(s) : " + a.laissees.map((l) => esc(l[0]) + " (" + esc(l[1]) + ")").join(", ") + ".</li>" : ""}
              <li>Elles ne sont plus <b>à facturer</b>, et l’assistant Stock & achats ne les rappelle plus.</li>
              <li>Le stock et la comptabilité ne bougent pas : aucune écriture n’est passée.</li>
            </ul><p class="text-muted small">On peut revenir en arrière : « ↩ Remettre à facturer ».</p>` },
          { fieldtype: "Small Text", fieldname: "motif", label: "Motif (facultatif)", description: "Par exemple : achat au comptant sans facture, fournisseur qui ne facture pas." },
        ],
        primary_action_label: "Confirmer : achat sans facture",
        primary_action: async (v) => {
          d.get_primary_btn().prop("disabled", true);
          try {
            await frappe.call({ method: API + "marquer", args: { commande: frm.doc.name, motif: v.motif || null }, freeze: true });
            d.hide();
            frappe.show_alert({ message: "Marquée « Achat sans facture » : plus rien à facturer sur cette commande.", indicator: "green" }, 6);
            frm.reload_doc();
          } finally { d.get_primary_btn().prop("disabled", false); }
        },
      });
      d.show();
    });
    $bouton.css({ background: "#fff4d6", border: "1px solid #f0a020", color: "#7a4a00", "font-weight": 600 })
      .attr("title", "Aucune facture ne viendra pour cette commande : ne plus la compter à facturer");
  },
});
