/**
 * Ancienne adresse du « Rapport Prime » (/app/rapport-prime, onglet Banque).
 *
 * L’écran vit maintenant dans l’onglet « Primes » du Suivi d’activité (07/12/2026) ; cette page
 * ne fait plus que renvoyer là-bas, en gardant l’année et l’employé de l’adresse, pour que les
 * anciens liens et favoris continuent de marcher.
 */
frappe.pages["rapport-prime"].on_page_load = function (wrapper) {
  frappe.ui.make_app_page({ parent: wrapper, title: "Primes", single_column: true });
};
frappe.pages["rapport-prime"].on_page_show = function () {
  const q = Object.assign({}, frappe.utils.get_query_params ? frappe.utils.get_query_params() : {}, frappe.route_options || {});
  frappe.route_flags.replace_route = true;
  frappe.set_route("suivi-activite", { onglet: "primes", annee: q.annee, employee: q.employee });
};
