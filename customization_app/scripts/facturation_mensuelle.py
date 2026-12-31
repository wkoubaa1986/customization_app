target = frappe.form_dict.get("facturation_customer")
today = frappe.utils.nowdate() if target is not None else (frappe.form_dict.get("facturation_month_end") or frappe.utils.nowdate())
SEND_EMAILS = frappe.form_dict.get("facturation_send_emails", "1") == "1"
SEND_SMS = SEND_EMAILS and frappe.form_dict.get("facturation_send_sms", "1") == "1"
created_invoices = []
ADMIN_EMAIL = "koubaawassim@gmail.com"

# La même ligne, jusqu'à la fin de la transaction du scheduler ou de la requête.
# Les lectures verrouillantes voient aussi la facture d'un passage qu'on vient d'attendre.
if not frappe.db.get_value("Server Script", "Facturation Autoaitque Compte Pro", "name",
                           for_update=True, wait=target is None):
    raise Exception("Script de facturation mensuelle introuvable.")

disabled_items = []
if target is not None:
    # Fonction interne fournie uniquement par le serveur de la page Clients Pro.
    verifier_client(target)
else:
    disabled_items = frappe.get_all("Item", filters={"disabled": 1}, pluck="name")
    for name in disabled_items:
        frappe.db.set_value("Item", name, "disabled", 0, update_modified=False)


# ----------------------------------------------------------------------
# 1) Récupérer les clients "Compte Pro" à facturer mensuellement
# ----------------------------------------------------------------------
livraisons = frappe.db.sql("""
    SELECT DISTINCT dn.customer, dn.name
    FROM `tabDelivery Note` dn
    JOIN `tabCustomer` Cust ON Cust.name=dn.customer AND Cust.disabled=0
    JOIN `tabDelivery Note Item` dni ON dni.parent=dn.name
    LEFT JOIN `tabSales Order` so ON so.name=dni.against_sales_order
    WHERE dn.docstatus=1 AND dn.is_return=0 AND dn.status!='Completed'
      AND (%s IS NULL OR dn.customer=%s)
      AND Cust.customer_group IN ('Technicien', 'Compte Pro', 'Quincaillerie', 'Pro Grand Rayon')
      AND Cust.custom_generation_facture_mensuelle='Oui'
      AND ((so.docstatus=1 AND so.status!='Closed' AND so.delivery_status='Fully Delivered')
           -- Avec un retour, la commande peut être « livrée en partie » : ce que le client garde reste à facturer.
           -- Jamais une commande clôturée : ERPNext la refuse, et le lot de tous les clients serait annulé.
           OR (so.docstatus=1 AND so.status!='Closed' AND EXISTS (
               SELECT 1 FROM `tabDelivery Note` ret
               WHERE ret.return_against=dn.name AND ret.docstatus=1 AND ret.is_return=1))
           OR COALESCE(dn.custom_reconciliation_stock, '')!='')
      AND dn.posting_date BETWEEN %s AND %s
      AND NOT EXISTS (
          SELECT 1 FROM `tabSales Invoice Item` sii
          JOIN `tabSales Invoice` si ON si.name=sii.parent
          WHERE sii.delivery_note=dn.name AND si.docstatus<2 FOR UPDATE
      )
    ORDER BY dn.customer, dn.name FOR UPDATE
""", (target, target, frappe.utils.get_first_day(today),
      today if target is not None else frappe.utils.get_last_day(today)), as_dict=True)

# Une ligne par BL, sans troncature ni découpage des noms par GROUP_CONCAT.
CP_SL = {}
for livraison in livraisons:
    if target is not None and livraison.customer != target:
        raise Exception("Le client du bon de livraison a changé.")
    CP_SL.setdefault(livraison.customer, []).append(livraison.name)

pris = []
ecartes = []
if target is not None:
    ecartes = expliquer_ecarts(target, today, CP_SL.get(target, []))
else:
    log(CP_SL)


# ----------------------------------------------------------------------
# 2) Helper : récupérer les paiements directs liés aux SO d’un BL
# ----------------------------------------------------------------------
def get_direct_payments_for_sales_order_of_delivery_note(delivery_note_name):
    results = []

    sales_orders = frappe.get_all(
        "Delivery Note Item",
        filters={"parent": delivery_note_name},
        fields=["against_sales_order"],
        group_by="against_sales_order",
    )

    for so in sales_orders:
        sales_order = so.get("against_sales_order")

        if not sales_order:
            continue

        payment_refs = frappe.get_all(
            "Payment Entry Reference",
            filters={
                "reference_doctype": "Sales Order",
                "reference_name": sales_order,
            },
            fields=["parent", "allocated_amount"],
        )

        for ref in payment_refs:
            pe = frappe.get_doc("Payment Entry", ref["parent"])

            results.append({
                "sales_order": sales_order,
                "payment_entry": pe.name,
                "payment_date": pe.posting_date,
                "paid_amount": pe.paid_amount,
                "allocated_amount": ref["allocated_amount"],
                "mode_of_payment": pe.mode_of_payment,
                "party": pe.party,
            })

    return results


# ----------------------------------------------------------------------
# 3) Helper : envoi email avec la facture en PJ
# ----------------------------------------------------------------------
def send_email_with_attachment(doctype, docname, recipients, subject, message):
    if not SEND_EMAILS or not recipients:
        return

    if isinstance(recipients, str):
        recipients_list = [recipients]
    else:
        recipients_list = recipients

    attachments = [
        frappe.attach_print(
            doctype=doctype,
            name=docname,
            print_letterhead=True,
        )
    ]

    return frappe.sendmail(
        recipients=recipients_list,
        cc=recipients_list,
        sender="aquaworld.servicing@gmail.com",
        subject=subject,
        message=message,
        delayed=True,
        attachments=attachments,
    )


# ----------------------------------------------------------------------
# 4) Récupérer le dernier numéro de facture mensuelle
# ----------------------------------------------------------------------
if target is None:
    Max_invoice = frappe.db.sql("""
        SELECT MAX(CAST(custom_numero_facture AS UNSIGNED)) AS max_invoice_number
        FROM `tabSales Invoice` so
        WHERE
            so.docstatus = 1
            AND so.posting_date BETWEEN %s AND %s
        FOR UPDATE
    """, (frappe.utils.get_first_day(today), frappe.utils.get_last_day(today)), as_dict=True)

    max_val = Max_invoice[0]["max_invoice_number"] if Max_invoice and Max_invoice[0].get("max_invoice_number") else 0
    Max_invoice = int(max_val)

# La série repart à 1 chaque 1er janvier (17/12/2026) : un numéro n'est « déjà pris » que par une
# facture de la MÊME année. Sans cette borne, janvier 2027 sauterait par-dessus les 1, 2, 3… de 2025
# et 2026 jusqu'au premier numéro libre de toutes les années.
annee_serie = frappe.utils.getdate(today).year
debut_serie = str(annee_serie) + "-01-01"
fin_serie = str(annee_serie) + "-12-31"

errors = []
i = 1


# ----------------------------------------------------------------------
# 5) Boucle clients
# ----------------------------------------------------------------------
for customer in CP_SL:
    try:
        BL_list = CP_SL[customer]
        if target is None:
            # Imprimer le PDF du client précédent a validé la transaction (journal d'accès de Frappe) et rendu
            # le verrou : le reprendre, et laisser les BL facturés entre-temps depuis Clients Pro.
            frappe.db.get_value("Server Script", "Facturation Autoaitque Compte Pro", "name", for_update=True)
            deja = frappe.db.sql("""
                SELECT sii.delivery_note FROM `tabSales Invoice Item` sii
                JOIN `tabSales Invoice` si ON si.name=sii.parent
                WHERE sii.delivery_note IN %s AND si.docstatus<2 FOR UPDATE
            """, (tuple(BL_list),), as_dict=True)
            deja = [ligne.delivery_note for ligne in deja]
            BL_list = [BL for BL in BL_list if BL not in deja]

        invoice_items = []

        # Liste des commandes liées aux BL.
        # Elle sert à cumuler les remises supplémentaires une seule fois par commande.
        sales_orders_for_discount = []

        template_total_BL = """
        <p><strong>Récapitulatif des bons de livraison :</strong></p>
        """

        Total_NP = 0

        # ------------------------------------------------------------------
        # 5.1 Parcourir les BL du client
        # ------------------------------------------------------------------
        for BL in BL_list:
            BL_i = frappe.get_doc("Delivery Note", BL)
            if target is not None and BL_i.customer != target:
                raise Exception("Le client du bon de livraison a changé.")
            # Un article rendu n'est pas facturé (31/12/2026) : la quantité gardée, par ligne du BL.
            rendus = frappe.call("customization_app.remise_retour.quantites_rendues", bl=BL)
            gardes = []
            valeur_rendue = 0
            for item in BL_i.items:
                rendu = frappe.utils.flt(rendus.get(item.name))
                valeur_rendue += rendu * frappe.utils.flt(item.rate)
                if not rendu or rendu < item.qty:
                    gardes.append((item, item.qty - rendu))
            if not gardes:
                if target is not None:
                    ecartes.append({"bl": BL, "date": str(BL_i.posting_date), "motif": "Tous les articles ont été rendus"})
                continue
            info = get_direct_payments_for_sales_order_of_delivery_note(BL)

            if not info:
                # BL d'échange (article réel livré à la place du placeholder, réconciliation de stock)
                # ou BL offert (total 0) : aucun paiement à chercher, on l'inclut et on le signale.
                if frappe.utils.flt(BL_i.grand_total) == 0 or BL_i.get("custom_reconciliation_stock"):
                    info = [{"mode_of_payment": "Échange / offert", "allocated_amount": 0}]
                elif target is not None:
                    ecartes.append({"bl": BL, "date": str(BL_i.posting_date), "motif": "Aucun paiement trouvé"})
                    continue
                else:
                    raise Exception(f"Aucun paiement trouvé pour le BL {BL}")

            date_i = frappe.utils.getdate(BL_i.posting_date)
            BL_TTC = BL_i.grand_total
            if valeur_rendue:
                BL_TTC = frappe.utils.flt(BL_i.grand_total * (1 - valeur_rendue / BL_i.total), 3)

            template_BL = """
            <p>
                <strong>Date :</strong> {{ context.date }},
                <strong>Numéro BL :</strong> {{ context.name }} ,
                <strong>Total BL TTC :</strong> {{ context.BL_TL }} ,
            </p>
            """

            context_bl = {
                "date": date_i,
                "name": BL,
                "BL_TL": str(BL_TTC),
                "pay_type": info[0]["mode_of_payment"],
                "pay_all": str(info[0]["allocated_amount"]),
            }

            html_message_i = frappe.render_template(template_BL, {"context": context_bl})
            template_total_BL = template_total_BL + html_message_i

            if target is not None:
                pris.append({"bl": BL, "date": str(date_i), "montant": BL_TTC})
            else:
                log(info)

            if info[0]["mode_of_payment"] == "Dette non payée":
                Total_NP += info[0]["allocated_amount"]

            # --------------------------------------------------------------
            # Items de BL vers facture
            # --------------------------------------------------------------
            for item, qte in gardes:
                item_i = {
                    "item_code": item.item_code,
                    "qty": qte,
                    "rate": item.rate,
                    "sales_order": item.against_sales_order,
                    "delivery_note": BL_i.name,
                    # lignes reliées : ERPNext peut alors passer le BL et la commande à « facturé »
                    "dn_detail": item.name,
                    "so_detail": item.so_detail,
                }

                # Collecter la commande liée à cette ligne BL
                # pour récupérer son discount_amount.
                if item.against_sales_order and item.against_sales_order not in sales_orders_for_discount:
                    sales_orders_for_discount.append(item.against_sales_order)

                invoice_items.append(item_i)

        # ------------------------------------------------------------------
        # Tout a été rendu : rien à facturer à ce client.
        if not invoice_items:
            continue

        # 5.2 Message dette, si nécessaire
        # ------------------------------------------------------------------
        # ------------------------------------------------------------------
        # 5.3 Création de la facture
        # ------------------------------------------------------------------
        if target is not None:
            activer_articles(invoice_items)
        new_invoice = frappe.new_doc("Sales Invoice")
        new_invoice.customer = customer
        # Lignes d'échange sans commande liée : ERPNext exige une commande sauf si le client y est autorisé.
        so_required = frappe.db.get_value("Customer", customer, "so_required", for_update=target is not None)
        if not so_required:
            frappe.db.set_value("Customer", customer, "so_required", 1, update_modified=False)
        new_invoice.company = "Aquaworld & Servicing"
        new_invoice.posting_date = today
        new_invoice.due_date = today
        new_invoice.set_posting_time = 1
        new_invoice.disable_rounded_total = 1
        new_invoice.ignore_pricing_rule = 1

        for item in invoice_items:
            new_invoice.append("items", item)

            # gérer les lignes gratuites
            if item["rate"] == 0:
                new_invoice.items[-1].rate = 0.00
                new_invoice.items[-1].is_free_item = 1
                new_invoice.items[-1].discount_percentage = 100

        # ------------------------------------------------------------------
        # 5.3.1 Cumul des remises supplémentaires des commandes client
        # ------------------------------------------------------------------
        # Le hook Sales Invoice partage la même règle de ristourne que
        # les factures manuelles et conserve la trace de son application.
        new_invoice.taxes_and_charges = "Vente Standard avec Timbre Fiscal - A&S"
        new_invoice.set_taxes()

        new_invoice.allocate_advances_automatically = 1
        new_invoice.only_include_allocated_payments = 1

        new_invoice.ignore_default_payment_terms_template = 1
        new_invoice.payment_terms_template = "Dette"

        # Calculer les taxes et totaux avec la remise avant insertion
        new_invoice.calculate_taxes_and_totals()

        new_invoice.insert()
        new_invoice.set_advances()

        # Le bouton conserve le numéro annuel du hook, comme une saisie manuelle.
        if target is not None:
            if not new_invoice.custom_numero_facture:
                raise Exception("Numéro de facture indisponible.")
            # La requête HTTP peut avoir ouvert sa vue de lecture avant le verrou. Relire le
            # numéro choisi par le hook dans l'état courant, brouillons compris.
            if frappe.db.get_value("Sales Invoice", {
                "custom_numero_facture": new_invoice.custom_numero_facture, "docstatus": ["<", 2],
                "name": ["!=", new_invoice.name],
                "posting_date": ["between", [debut_serie, fin_serie]]
            }, "name", for_update=True):
                raise Exception("Numéro de facture déjà pris.")
        else:
            while frappe.db.exists("Sales Invoice", {
                "custom_numero_facture": str(Max_invoice + i), "docstatus": ["<", 2],
                "name": ["!=", new_invoice.name],
                "posting_date": ["between", [debut_serie, fin_serie]]
            }):
                i = i + 1
            new_invoice.custom_numero_facture = str(Max_invoice + i)

        # Recalcul final après allocation des avances
        new_invoice.calculate_taxes_and_totals()
        new_invoice.save()
        if target is not None:
            prior_credit = affecter_credits(new_invoice.name)
        else:
            prior_credit = frappe.call(
                "customization_app.facturation_credits.apply_available_credits",
                invoice=new_invoice.name,
            )
        new_invoice.reload()
        # Facture validée automatiquement : plus de brouillon à soumettre à la main, plus de doublon possible.
        new_invoice.submit()
        if target is not None:
            if not so_required:
                frappe.db.set_value("Customer", customer, "so_required", so_required, update_modified=False)
            new_invoice.reload()
        total_discount_amount = new_invoice.discount_amount
        mention_retour = frappe.call("customization_app.remise_retour.mention", invoice=new_invoice.name)

        # ------------------------------------------------------------------
        # 5.3.2 Résumé total des ristournes pour l'email
        # ------------------------------------------------------------------
        template_discount_summary = """
        <p>
            <strong>Total des remises appliquées :</strong> {{ context.total_discount }} TND<br>
            {% if context.mention_retour %}{{ context.mention_retour }}<br>{% endif %}
            <strong>Total facture TTC après remise :</strong> {{ context.invoice_total }} TND
        </p>
        """

        context_discount_summary = {
            "total_discount": str(frappe.utils.flt(total_discount_amount, 3)),
            "invoice_total": str(frappe.utils.flt(new_invoice.grand_total, 3)),
            "mention_retour": mention_retour,
        }

        html_discount_summary = frappe.render_template(
            template_discount_summary,
            {"context": context_discount_summary}
        )

        # ------------------------------------------------------------------
        # 5.4 Récupérer les contacts du client
        # ------------------------------------------------------------------
        sql_query = """
            SELECT DISTINCT
                con.first_name,
                con.last_name,
                GROUP_CONCAT(DISTINCT email.email_id SEPARATOR '/*/') AS emails,
                GROUP_CONCAT(DISTINCT phone.phone SEPARATOR '/*/') AS phones
            FROM
                `tabContact` con
            JOIN
                `tabDynamic Link` dl ON con.name = dl.parent
            LEFT JOIN
                `tabContact Email` email ON con.name = email.parent
            LEFT JOIN
                `tabContact Phone` phone ON con.name = phone.parent
            WHERE
                dl.link_doctype = 'Customer'
                AND dl.link_name = %s
        """

        contact_details = frappe.db.sql(sql_query, (customer,), as_dict=1)

        if target is None and SEND_EMAILS and not contact_details:
            raise Exception(f"Aucun contact trouvé pour le client {customer}")

        contact = contact_details[0] if contact_details else {}

        if target is None and SEND_EMAILS and not contact.get("emails"):
            raise Exception(f"Aucun email pour le client {customer}")

        emails = (contact.get("emails") or "").split("/*/")
        date_i = frappe.utils.getdate(today)

        Nom_fac = (
            "FAC"
            + "-"
            + str(date_i.month).zfill(2)
            + "-"
            + str(date_i.year)
            + "-"
            + str(new_invoice.custom_numero_facture).zfill(5)
        )

        template_email = """
            <p>Bonsoir {{ context.name }},</p>

            <p>
                Nous espérons que ce message vous trouve bien.
                {% if context.anticipee %}
                Veuillez trouver ci-joint la facture des livraisons du mois jusqu’au {{ context.date }} inclus.
                {% else %}
                Veuillez trouver ci-joint la facture pour le mois de
                [{{ context.mois }}/{{ context.annee }}], couvrant les produits fournis pendant cette période :
                {% endif %}
            </p>

            <p>
                <strong>Numéro de Facture :</strong> {{ context.NF }}<br>
                <strong>Date de la facture :</strong> {{ context.date }}<br>
                <strong>Montant Total TTC :</strong> {{ context.total_ttc }} TND
            </p>

            {% if context.anticipee %}
            <p>Voici les livraisons comprises dans cette facture :</p>
            {% else %}
            <p>Voici les détails de vos commandes pour le mois de [{{ context.mois }}/{{ context.annee }}] :</p>
            {% endif %}
            {{ context.BL }}

            {{ context.discount_summary }}

            <p>
                Veuillez trouver ci-joint la facture {{ context.nomFac }}.
                Nous vous prions de vérifier les détails et de nous contacter en cas de divergence
                ou pour toute autre question.
            </p>

            <p>
                Nous apprécions votre confiance envers Aqua World et espérons continuer à vous servir
                avec la même excellence à l'avenir.
            </p>

            {{ context.payment_summary }}

            <p>Cordialement,<br>AquaWorld & Servicing</p>
        """

        context_mail = {
            "anticipee": target is not None,
            "name": contact.get("first_name") or customer,
            "mois": str(date_i.month).zfill(2),
            "annee": date_i.year,
            "NF": Nom_fac,
            "date": str(today),
            "BL": template_total_BL,
            "discount_summary": html_discount_summary,
            "total_ttc": str(frappe.utils.flt(new_invoice.grand_total, 3)),
            "nomFac": Nom_fac,
            "payment_summary": resume_paiements(new_invoice.name, Nom_fac, prior_credit) if target is not None else frappe.call(
                "customization_app.facturation_paiements.invoice_payment_summary",
                invoice=new_invoice.name, prior_credit=prior_credit,
            ),
        }

        html_message = frappe.render_template(template_email, {"context": context_mail})
        if target is None:
            log(html_message)

        iemail = emails[0]

        i = i + 1

        # ------------------------------------------------------------------
        # 5.5 Envoi de l'email avec la facture
        # ------------------------------------------------------------------
        # Le bouton vérifie l'aperçu et les destinataires avant d'utiliser ce même envoi.
        if target is None:
            send_email_with_attachment(
                "Sales Invoice",
                new_invoice.name,
                iemail,
                Nom_fac,
                html_message,
            )

            if SEND_SMS:
                frappe.call("customization_app.facturation_sms.enqueue_invoice_ready", invoice=new_invoice.name)

        created_invoices.append({"name": new_invoice.name, "customer": customer,
            "grand_total": new_invoice.grand_total, "discount_amount": new_invoice.discount_amount,
            "outstanding_amount": new_invoice.outstanding_amount,
            "delivery_notes": BL_list if target is None else [p["bl"] for p in pris], "docstatus": new_invoice.docstatus})

    except Exception as e:
        if target is not None:
            raise
        frappe.log_error(
            str(e),
            f"Erreur génération facture mensuelle Compte Pro - Client {customer}"
        )

        errors.append({
            "customer": customer,
            "error": str(e),
        })


# ----------------------------------------------------------------------
# Réactiver l'état disabled des articles désactivés avant le script
# ----------------------------------------------------------------------
for name in disabled_items:
    frappe.db.set_value("Item", name, "disabled", 1, update_modified=False)


# ----------------------------------------------------------------------
# 6) Si erreurs, envoi d’un email récap à l’admin
# ----------------------------------------------------------------------
if errors and SEND_EMAILS:
    rows = []

    for err in errors:
        rows.append(f"- Client: {err['customer']}, Erreur: {err['error']}")

    body = (
        "<p>Bonjour Wassim,</p>"
        "<p>Le script planifié <b>Facturation mensuelle Compte Pro</b> a rencontré des erreurs :</p>"
        "<pre style='white-space: pre-wrap;'>"
        + "\n".join(rows) +
        "</pre>"
        "<p>Vérifie les logs dans ERPNext (Error Log) pour plus de détails.</p>"
    )

    try:
        frappe.sendmail(
            recipients=[ADMIN_EMAIL],
            subject="⚠️ Erreurs Cron - Facturation mensuelle Compte Pro",
            message=body,
            delayed=True,
        )
    except Exception as e:
        frappe.log_error(
            str(e),
            "Erreur envoi email admin - Facturation mensuelle Compte Pro"
        )

# Aucun commit intermédiaire : une erreur annule tout le lot du scheduler.
if errors:
    raise Exception("Facturation mensuelle annulée : " + str(errors))
