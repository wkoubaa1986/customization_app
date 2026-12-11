// Liste des factures demandées : la couleur dit s'il y a quelque chose à faire.
frappe.listview_settings["Facture Demandee"] = {
    add_fields: ["etat", "a_faire", "client"],
    get_indicator(doc) {
        const couleurs = {
            "À facturer": "blue", "Facture envoyée": "green", "E-mail demandé par SMS": "orange",
            "Matricule fiscal manquant": "red", "Coordonnées manquantes": "red", "Sans facture": "gray", "Échec": "red",
        };
        return [__(doc.etat), couleurs[doc.etat] || "gray", "etat,=," + doc.etat];
    },
    onload(listview) {
        if (!frappe.route_options && !listview.filter_area.get().length) {
            listview.filter_area.add([["Facture Demandee", "etat", "in",
                ["Matricule fiscal manquant", "Coordonnées manquantes", "E-mail demandé par SMS", "Échec", "À facturer"]]]);
        }
    },
};
