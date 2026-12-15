/**
 * Tâche de travail — consultation seule quand la tâche est celle d'un employé hors de ma liste (18/11/2026).
 *
 * Tout employé peut désormais OUVRIR toute tâche (l'historique d'un client ne dépend pas de qui a fait le travail,
 * même parti) ; mais il ne peut modifier que celles des employés de sa liste. Le serveur refuse déjà
 * l'enregistrement (customization_app.tache_lecture) : ici on le dit d'emblée, fiche figée, plutôt que de laisser
 * saisir puis refuser.
 */
(function () {
    frappe.ui.form.on("Tache de travail", {
        refresh(frm) {
            if (frm.is_new()) return;
            const nom = frm.doc.name;
            frappe.call({ method: "customization_app.tache_lecture.droits", args: { tache: nom } }).then((r) => {
                const d = r.message || {};
                if (frm.doc.name !== nom || d.modifiable !== false) return;
                frm.disable_form();
                frm.set_intro(__("Consultation seule : cette tâche est celle de {0}.", [frappe.utils.escape_html(d.employe || "—")]), "blue");
            });
        },
    });
})();

/**
 * « En renfort » (08/12/2026) : sous le champ, qui est libre à ce créneau et qui est déjà pris.
 * Ici, et non dans le dossier du DocType : « Tache de travail » est un DocType personnalisé, Frappe n'en charge
 * pas le fichier .js — seuls les scripts de app_include_js atteignent la fiche.
 */
(function () {
    const TDT_RENFORT_AIDE = "Les techniciens qui accompagnent le chef : la tâche apparaît aussi dans leur journée, "
      + "la prime de main-d'œuvre se partage à parts égales.";

    function tdt_renfort_dispo(frm) {
      if (!frm.fields_dict.renfort) return;
      const absence = ["Congé", "Jour de récupération"].includes(frm.doc.custom_type_dintervention);
      if (!frm.doc.starts_on || absence || frm.doc.status !== "Open") {
        frm.set_df_property("renfort", "description", TDT_RENFORT_AIDE);
        return;
      }
      frappe.xcall("customization_app.renfort.disponibles", {
        starts_on: frm.doc.starts_on, ends_on: frm.doc.ends_on || null,
        tache: frm.is_new() ? null : frm.doc.name, chef: frm.doc.custom_choix_du_staff || null,
      }).then((liste) => {
        const esc = frappe.utils.escape_html;
        const libres = (liste || []).filter((e) => !e.taches).map((e) => esc(e.nom));
        const occupes = (liste || []).filter((e) => e.taches).map((e) => `${esc(e.nom)} (${e.taches})`);
        frm.set_df_property("renfort", "description", `${TDT_RENFORT_AIDE}<br>🟢 Libres à cette heure : ${libres.join(", ") || "personne"}`
          + (occupes.length ? `<br>🔴 Déjà pris à cette heure : ${occupes.join(", ")}` : ""));
      }).catch(() => frm.set_df_property("renfort", "description", TDT_RENFORT_AIDE));
    }

    frappe.ui.form.on("Tache de travail", {
      // La liste du champ : les employés actifs seulement (15/12/2026). Le filtre posé sur Tache Renfort.employe
      // (link_filters) ne sert pas ici : un champ « Table MultiSelect » ne lit que ses propres filtres.
      setup(frm) {
        frm.set_query("renfort", () => ({ filters: { status: "Active" } }));
      },
      refresh: tdt_renfort_dispo,
      starts_on: tdt_renfort_dispo,
      ends_on: tdt_renfort_dispo,
      custom_choix_du_staff: tdt_renfort_dispo,
    });
})();
