frappe.pages['relance-paiements'].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __('Relance Paiements Clients'),
		single_column: true,
	});

	wrapper.relance_paiements = new RelancePaiements(page);
};
frappe.pages['relance-paiements'].on_page_show = function (wrapper) {
	const vue = wrapper.relance_paiements;
	// La barre du lundi (relance_lundi_barre.js) ouvre la page sur « Relancé par » = l'employé connecté.
	const voulu = frappe.route_options?.relance_par;
	if (vue && voulu) {
		vue.filtre_resp = String(voulu);
		frappe.route_options = null;
		if (!vue.deja_affichee && vue.clients.length) { vue.render_responsables(); vue.apply_filters(); }
	}
	if (vue?.deja_affichee) vue.load(true);
	if (vue) vue.deja_affichee = true;
};

class RelancePaiements {
	constructor(page) {
		this.page = page;
		this.$body = $(page.body);
		this.clients = [];
		this.filtered = [];
		this.selected = new Set();
		this.kpi = {};
		this.sort_desc = true;
		// Le détail vit SOUS le client, plié par défaut. `details` garde ce qui a été chargé —
		// replier puis rouvrir ne doit pas relancer une requête — et `debt_sel` retient les dettes
		// cochées, client par client, pour survivre à un tri ou à un changement de filtre.
		this.expanded = new Set();
		this.details = {};
		this.debt_sel = {};
		this.histo = {};
		// 🏷 Badges de paiement (badges_client) : mauvais payeur / dette en cours sur chaque ligne, et la liste des
		// clients « À surveiller », y compris ceux dont la dette a été soldée.
		this.badges = {};
		this.surveiller = [];
		this.factures = {};	// 🧾 factures demandées par client (facture_demandee, 11/12/2026)
		this.retenues = {};	// 🧾 dettes qui sont une retenue à la source attendue (relance_retenue, 11/12/2026)
		this.perte_dette = { peut: false };	// 💸 la direction peut passer une dette en perte (perte_dette, 11/12/2026)
		this.surveiller_ouvert = false;
		// 👤 Qui relance la dette de qui (Config Prime, onglet « Suivi des paiements ») : le résumé par
		// personne, et le filtre posé en cliquant sur une de ses cartes (null = tout le monde).
		this.suivi = { responsables: [], jours: null, ras: null, peut_affecter: false };
		this.filtre_resp = null;

		this.inject_styles();
		this.render_layout();
		this.setup_filters();
		this.bind_actions();
		this.lecture = 0;
		$(document).on('profils-paiement-actualises', () => {
			if (this.$body.is(':visible')) this.load(true);
		});
		this.load();
	}

	// ---------------------------------------------------------------
	//  Helpers de formatage
	// ---------------------------------------------------------------
	fmt(val) {
		const n = Number(val || 0);
		return n.toLocaleString('fr-FR', {
			minimumFractionDigits: 3,
			maximumFractionDigits: 3,
		});
	}

	tnd(val) {
		return this.fmt(val) + ' TND';
	}

	esc(s) {
		return frappe.utils.escape_html(s == null ? '' : String(s));
	}

	// ---------------------------------------------------------------
	//  Styles
	// ---------------------------------------------------------------
	inject_styles() {
		if (document.getElementById('relance-paiements-styles')) return;
		const css = `
		.rp-toolbar { display:flex; flex-wrap:wrap; gap:10px; align-items:flex-end; margin-bottom:14px;
		              padding:10px 12px; border:1px solid #e2e8f0; border-radius:10px; background:#f8fafc; }
		.rp-toolbar .rp-filtre .frappe-control { margin-bottom:0; }
		.rp-toolbar .rp-filtre .control-label { font-size:11px; color:#64748b; margin-bottom:2px; }
		.rp-kpis { display:flex; flex-wrap:wrap; gap:12px; margin-bottom:18px; }
		.rp-kpi { flex:1 1 160px; background:#fff; border:1px solid #e2e8f0; border-radius:10px;
			padding:14px 16px; box-shadow:0 1px 2px rgba(0,0,0,.04); }
		.rp-kpi .lbl { font-size:11px; text-transform:uppercase; letter-spacing:.4px; color:#64748b; }
		.rp-kpi .val { font-size:20px; font-weight:700; margin-top:4px; }
		.rp-kpi.main { background:#1e293b; border-color:#1e293b; }
		.rp-kpi.main .lbl, .rp-kpi.main .val { color:#fff; }
		.rp-kpi.dettes .val { color:#1e40af; }
		.rp-kpi.cheques .val { color:#dc2626; }
		.rp-kpi.traites .val { color:#ea580c; }
		.rp-kpi.clients .val { color:#0f766e; }
		.rp-kpi.mauvais, .rp-kpi.surv { cursor:pointer; }
		.rp-kpi.mauvais { border-color:#fca5a5; background:#fef2f2; } .rp-kpi.mauvais .val { color:#b91c1c; }
		.rp-kpi.surv { border-color:#fde047; background:#fefce8; } .rp-kpi.surv .val { color:#854d0e; }
		.rp-kpi .sous { font-size:11px; color:#64748b; margin-top:2px; }
		.rp-kpi.actif { box-shadow:0 0 0 2px #0f172a inset; }
		.rp-resp-zone { margin:-6px 0 18px; }
		.rp-resp-titre { font-size:12px; font-weight:700; color:#334155; margin-bottom:8px; }
		.rp-resp-titre span { font-weight:400; color:#64748b; margin-left:6px; }
		.rp-resps { display:flex; flex-wrap:wrap; gap:10px; }
		.rp-resp { flex:1 1 200px; max-width:320px; background:#fff; border:1px solid #e2e8f0; border-radius:10px; padding:10px 14px; cursor:pointer; }
		.rp-resp:hover { border-color:#94a3b8; }
		.rp-resp.actif { box-shadow:0 0 0 2px #0f172a inset; }
		.rp-resp.vide { background:#fef2f2; border-color:#fca5a5; }
		.rp-resp .nom { font-weight:700; font-size:13px; }
		.rp-resp .val { font-size:17px; font-weight:700; margin-top:2px; }
		.rp-resp .sous { font-size:11.5px; color:#64748b; margin-top:2px; }
		.rp-resp .sous b.rouge { color:#b91c1c; } .rp-resp .sous b.vert { color:#15803d; }
		.rp-resp.ras { cursor:default; background:#f8fafc; }
		.rp-qui { font-size:12px; font-weight:600; white-space:nowrap; }
		.rp-accord { display:inline-block; margin-top:3px; font-size:10.5px; font-weight:700; padding:1px 8px; border-radius:8px; background:#dbeafe; color:#1e40af; white-space:nowrap; }
		.rp-accord.fini { background:#e5e7eb; color:#4b5563; } .rp-accord.clic { cursor:pointer; }
		.rp-accord-btn { border:0; background:none; cursor:pointer; padding:0 3px; font-size:12px; line-height:1; opacity:.45; }
		.rp-accord-btn:hover { opacity:1; }
		.rp-hors { display:inline-block; margin-top:3px; font-size:10.5px; font-weight:700; padding:1px 8px; border-radius:8px; background:#f97316; color:#fff; white-space:nowrap; }
		.rp-dette-livree-resume { margin-top:4px; font-size:11px; color:#334155; }
		.rp-dette-livree-resume .alerte { color:#92400e; font-weight:600; }
		.rp-dette-livree-detail { padding:10px; border-bottom:1px solid #e2e8f0; font-size:12px; }
		.rp-dette-livree-detail summary { cursor:pointer; font-weight:600; }
		.rp-dette-livree-detail p { margin:7px 0; color:#475569; }
		.rp-dette-livree-detail .rp-anomalies { color:#92400e; margin:7px 0; padding-left:20px; }
		.rp-qui-ligne { display:flex; align-items:center; gap:4px; }
		.rp-qui-main { font-size:11px; }
		.rp-qui-edit { border:0; background:none; color:#64748b; cursor:pointer; padding:0 3px; font-size:13px; line-height:1; }
		.rp-qui-edit:hover { color:#0f172a; }
		.rp-qui-sous { font-size:11px; color:#64748b; white-space:nowrap; }
		.rp-qui-sous.rouge { color:#b91c1c; font-weight:600; } .rp-qui-sous.vert { color:#15803d; }
		.rp-part { font-size:11.5px; white-space:nowrap; } .rp-part b { font-weight:600; } .rp-part .m { color:#475569; }
		.rp-part-pourquoi { font-size:10.5px; color:#64748b; white-space:normal; max-width:190px; }
		.rp-pas-livre { display:inline-block; margin-top:3px; font-size:10.5px; font-weight:700; padding:1px 8px; border-radius:8px; background:#e2e8f0; color:#334155; white-space:nowrap; }
		tr.rp-row-pas-livre > td { background:#f8fafc; color:#64748b; }
		a.rp-fiche { color:inherit; } a.rp-fiche:hover b { text-decoration:underline; color:#1d4ed8; }
		.rp-amt-relancer { font-size:11px; font-weight:600; color:#334155; white-space:nowrap; }
		.rp-resp.pas-livre { background:#f8fafc; border-style:dashed; }
		.rp-resp.perte { background:#faf5ff; border-style:dashed; }
		.rp-perte { display:inline-block; margin-top:3px; font-size:10.5px; font-weight:700; padding:1px 8px; border-radius:8px; background:#ede9fe; color:#5b21b6; white-space:nowrap; }
		.rp-surveiller { background:#fff; border:1px solid #fde047; border-radius:10px; margin-bottom:18px; overflow:auto; }
		.rp-surveiller .titre { padding:10px 12px; font-weight:700; background:#fefce8; border-bottom:1px solid #fde047; }
		.rp-surveiller .titre span { font-weight:400; color:#64748b; font-size:12px; }

		.rp-toolbar { display:flex; flex-wrap:wrap; gap:10px; align-items:flex-end; margin-bottom:14px; }
		.rp-toolbar .form-group { margin-bottom:0; }
		.rp-actions { margin-left:auto; display:flex; gap:8px; align-items:center; }

		.rp-table-wrap { background:#fff; border:1px solid #e2e8f0; border-radius:10px; overflow:auto; }
		table.rp-table { width:100%; border-collapse:collapse; font-size:13px; }
		table.rp-table th { background:#f8fafc; text-align:left; padding:10px 12px; font-weight:600;
			color:#475569; border-bottom:1px solid #e2e8f0; white-space:nowrap; position:sticky; top:0; }
		table.rp-table td { padding:9px 12px; border-bottom:1px solid #f1f5f9; vertical-align:middle; }
		table.rp-table tr:hover td { background:#f8fafc; }
		table.rp-table .num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
		.rp-amt-dettes { color:#1e40af; font-weight:600; }
		.rp-amt-cheques { color:#dc2626; font-weight:600; }
		.rp-amt-traites { color:#ea580c; font-weight:600; }
		.rp-amt-total { font-weight:700; color:#0f172a; }
		.rp-grp { display:inline-block; padding:2px 8px; border-radius:20px; background:#eef2ff;
			color:#4338ca; font-size:11px; }
		.rp-th-sort { cursor:pointer; }
		.rp-empty { padding:40px; text-align:center; color:#94a3b8; }
		.rp-no-phone { color:#cbd5e1; font-style:italic; }
		.rp-btn-mini { padding:3px 8px; font-size:12px; border:1px solid #cbd5e1; background:#fff;
			border-radius:6px; cursor:pointer; white-space:nowrap; }
		.rp-btn-mini:hover { background:#f1f5f9; }
		.rp-selbar { display:none; align-items:center; gap:12px; background:#1e293b; color:#fff;
			padding:8px 14px; border-radius:8px; margin-bottom:12px; }
		.rp-selbar.show { display:flex; }

		.rp-detail-table { width:100%; border-collapse:collapse; font-size:12px; }
		.rp-detail-table th { background:#f8fafc; text-align:left; padding:7px 9px; border-bottom:1px solid #e2e8f0; }
		.rp-detail-table td { padding:6px 9px; border-bottom:1px solid #f1f5f9; }
		.rp-ref { display:inline-block; font-size:11px; background:#f1f5f9; border-radius:4px;
			padding:1px 6px; margin:1px; }
		.rp-note-row td { background:#fcfcfd !important; padding-top:0 !important; }
		.rp-note { font-size:11px; border-radius:6px; padding:4px 8px; margin:2px 0; display:block; }
		.rp-note-open { background:#fffbeb; color:#92400e; border:1px solid #fde68a; }
		.rp-note-done { background:#fef2f2; color:#b91c1c; border:1px solid #fecaca; font-weight:600; }
		.rp-note-neutral { background:#f1f5f9; color:#475569; border:1px solid #e2e8f0; }
		/* Un commentaire qui explique la dette (caisse, commande, tâche) : en bleu, distinct des alertes. */
		.rp-note-cmt { background:#eff6ff; color:#1e3a8a; border:1px solid #bfdbfe; }
		.rp-note-cmt .qui { font-weight:600; }
		.rp-note-cmt .rp-ref { background:#dbeafe; }
		/* Sous le nom du client : la dernière relance et le dernier commentaire d'une dette, lisibles
		   sans déplier. Une ligne chacun, coupée ; le texte entier est dans l'infobulle. */
		.rp-mini { font-size:11px; color:#475569; margin-top:3px; max-width:340px; white-space:nowrap;
		           overflow:hidden; text-overflow:ellipsis; cursor:pointer; }
		.rp-mini.cmt { color:#1e40af; }
		.rp-mini .n { display:inline-block; font-size:10px; font-weight:700; border-radius:8px; padding:0 5px;
		              background:#e2e8f0; color:#334155; margin-left:4px; }
		.rp-histo-par { font-size:11px; color:#64748b; margin-left:6px; }

		/* Le détail déplié sous son client : encadré et décalé, pour qu'on voie d'un coup d'œil
		   où il commence et à quelle ligne il appartient. */
		.rp-open > td { background:#f8fafc; }
		.rp-detail-row > td { background:#f8fafc !important; padding:0 8px 10px !important; }
		.rp-panneau { border:1px solid #e2e8f0; border-radius:8px; background:#fff; overflow:hidden; }
		.rp-panneau-barre { display:flex; align-items:center; gap:12px; padding:8px 10px;
		                    background:#f8fafc; border-bottom:1px solid #e2e8f0; font-size:12px; }
		.rp-panneau-barre label { margin:0; font-weight:600; cursor:pointer; }
		.rp-panneau-total { color:#475569; }
		/* Une dette décochée reste LISIBLE mais visiblement hors de la relance : la masquer
		   ferait croire qu'elle n'existe pas, alors qu'elle reste due. */
		.rp-ecartee > td { opacity:.45; }
		.rp-detail-table .rp-ref { cursor:pointer; }
		.rp-detail-table .rp-ref:hover { background:#e2e8f0; text-decoration:underline; }
		.rp-btn-mini[disabled] { opacity:.5; cursor:not-allowed; }
		/* Le nombre de dettes visées par un message, dans la fenêtre d'envoi. */
		.rp-msg-cible { font-size:11px; color:#0369a1; background:#e0f2fe; border-radius:4px;
		                padding:1px 6px; }
		.rp-msg-card { border:1px solid #e2e8f0; border-radius:8px; padding:10px; margin-bottom:10px; background:#fff; }
		.rp-msg-card .hdr { font-weight:600; margin-bottom:6px; display:flex; justify-content:space-between; }
		.rp-msg-card textarea { width:100%; font-size:12px; border:1px solid #cbd5e1; border-radius:6px; padding:6px; }
		.rp-msg-card .meta { font-size:11px; color:#64748b; margin-top:4px; }
		.rp-histo-wrap { margin-top:14px; border-top:1px dashed #e2e8f0; padding-top:10px; }
		.rp-histo-title { font-weight:600; font-size:12px; color:#334155; margin-bottom:8px; }
		.rp-histo-item { border-left:3px solid #cbd5e1; padding:4px 0 4px 10px; margin-bottom:6px; }
		.rp-histo-type { font-size:12px; font-weight:600; color:#0f172a; }
		.rp-histo-date { font-size:11px; color:#94a3b8; margin-left:8px; }
		.rp-histo-note { font-size:12px; color:#475569; margin-top:2px; }
		/* Sur quelles dettes portait la relance (04/12/2026) */
		.rp-histo-dettes { font-size:11.5px; color:#475569; margin-top:3px; }
		.rp-histo-dettes.m { color:#94a3b8; }
		.rp-histo-dette { display:inline-block; background:#eef2ff; color:#3730a3; border-radius:999px; padding:0 8px; margin:1px 2px 1px 0; white-space:nowrap; }
		.rp-relance-dette { font-size:12px; color:#7c2d12; background:#fff7ed; border-left:3px solid #fb923c; border-radius:4px; padding:2px 8px; margin:2px 0; }
		.rp-relance-dette.m { color:#9a3412; background:none; border:none; }
		.rp-tel-dettes { border:1px solid #e2e8f0; border-radius:8px; padding:8px 10px; margin-bottom:10px; background:#f8fafc; }
		.rp-tel-dettes .t { font-weight:700; margin-bottom:4px; } .rp-tel-dettes .m { font-weight:400; color:#64748b; font-size:12px; }
		.rp-tel-dettes label { display:flex; gap:8px; align-items:center; margin:0; padding:4px 0; font-weight:400; border-top:1px solid #eef2f7; cursor:pointer; }
		.rp-tel-dettes label .d { color:#64748b; white-space:nowrap; } .rp-tel-dettes label .p { flex:1 1 auto; font-weight:600; }
		.rp-tel-dettes label .l { color:#64748b; font-size:12px; } .rp-tel-dettes label b { white-space:nowrap; }
		.rp-tel-dettes .tot { border-top:1px solid #cbd5e1; margin-top:4px; padding-top:5px; text-align:right; }
		.rp-histo-empty { font-size:12px; color:#94a3b8; padding:6px 0; }
		.rp-detail-histo { padding:0 2px; }
		.rp-guide { font-size:13px; color:#334155; line-height:1.55; }
		.rp-guide h4 { margin:16px 0 6px; font-size:14px; color:#0f172a; border-bottom:1px solid #e2e8f0; padding-bottom:4px; }
		.rp-guide ul, .rp-guide ol { margin:0 0 6px 18px; padding:0; }
		.rp-guide li { margin-bottom:4px; }
		.rp-guide-intro { background:#f0f9ff; border-left:3px solid #0ea5e9; padding:8px 12px; border-radius:6px; }
		.rp-guide-note { background:#f8fafc; border:1px solid #e2e8f0; padding:8px 12px; border-radius:6px; margin-top:14px; font-size:12px; color:#475569; }
		`;
		$('<style>', { id: 'relance-paiements-styles', html: css }).appendTo('head');
	}

	// ---------------------------------------------------------------
	//  Filtres dans le header de la page
	// ---------------------------------------------------------------
	// Les filtres vivent DANS la page (barre au-dessus des KPI), pas dans l'en-tête Frappe :
	// la ligne « page-form » n'apparaissait pas à l'écran (demande utilisateur 16/09/2026).
	// La recherche porte sur le NOM et le TÉLÉPHONE, filtrée à la frappe.
	setup_filters() {
		const $bar = this.$body.find('.rp-toolbar');
		const controle = (df, largeur) => {
			const $w = $(`<div class="rp-filtre" style="min-width:${largeur}px;flex:1"></div>`).appendTo($bar);
			const c = frappe.ui.form.make_control({ df, parent: $w, render_input: true });
			c.refresh();
			return c;
		};
		this.search_field = controle({
			fieldname: 'search', fieldtype: 'Data',
			label: __('Recherche client'),
			placeholder: __('Nom ou téléphone…'),
			change: () => this.apply_filters(),
		}, 220);
		this.search_field.$input.attr('autocomplete', 'off')
			.on('input', frappe.utils.debounce(() => this.apply_filters(), 200));
		this.group_field = controle({
			fieldname: 'customer_group', fieldtype: 'Link', options: 'Customer Group',
			label: __('Groupe client'), placeholder: __('Tous les groupes'),
			change: () => this.apply_filters(),
		}, 180);
		this.type_field = controle({
			fieldname: 'debt_type', fieldtype: 'Select',
			label: __('Type de dette'),
			options: [
				{ value: '', label: __('Tous') },
				{ value: 'dettes', label: __('Dettes') },
				{ value: 'cheques', label: __('Chèques sans provision') },
				{ value: 'traites', label: __('Traites sans provision') },
			],
			change: () => this.apply_filters(),
		}, 180);
		this.paie_field = controle({
			fieldname: 'paiement', fieldtype: 'Select',
			label: __('Paiement'),
			options: [
				{ value: '', label: __('Tous') },
				{ value: 'Attention impayé', label: __('Attention impayé') },
				{ value: 'À surveiller', label: __('À surveiller') },
				{ value: 'Mauvais payeur', label: __('Mauvais payeurs') },
				{ value: 'En retard', label: __('En retard') },
				{ value: 'À rapprocher', label: __('À rapprocher') },
				{ value: 'Dette en cours', label: __('Dette en cours') },
				{ value: 'En règle', label: __('En règle') },
				{ value: 'Aucun achat', label: __('Aucun achat') },
			],
			change: () => { this.apply_filters(); this.render_kpis(); },
		}, 170);
		// 👤 « Relancé par » : la même chose qu'un clic sur une carte « Qui relance ». Les personnes
		// viennent des données (render_responsables remplit la liste).
		this.resp_field = controle({
			fieldname: 'relance_par', fieldtype: 'Select',
			label: __('Relancé par'),
			options: [{ value: '', label: __('Tout le monde') }],
			change: () => {
				const v = this.resp_field.get_value() || '';
				const voulu = v === '' ? null : v === '__personne__' ? '' : v;
				if (voulu === this.filtre_resp) return;
				this.filtre_resp = voulu;
				this.render_responsables();
				this.apply_filters();
			},
		}, 170);
		$(`<button class="btn btn-sm btn-light rp-filtre-reset" style="align-self:flex-end">✕ ${__('Effacer')}</button>`)
			.appendTo($bar);
		$bar.find('.rp-filtre-reset').on('click', () => {
			this.search_field.set_value('');
			this.group_field.set_value('');
			this.type_field.set_value('');
			this.paie_field.set_value('');
			this.resp_field.$input.val('');
			this.filtre_resp = null;
			this.render_responsables();
			this.apply_filters();
			this.render_kpis();
		});
	}

	bind_actions() {
		this.page.set_primary_action(__('Actualiser'), () => this.load(), 'refresh');
		this.page.add_menu_item(__('Exporter Excel'), () => this.export_excel());
		this.page.add_menu_item(__('📖 Guide d\'utilisation'), () => this.open_guide_dialog());
		this.page.set_secondary_action(__('📖 Guide'), () => this.open_guide_dialog());
		// 🧾 Les factures demandées par les clients après un entretien ou une réparation : la liste de ce qu'il reste à faire.
		this.page.add_inner_button(__('🧾 Factures demandées'), () => frappe.set_route('List', 'Facture Demandee'));
	}

	// ---------------------------------------------------------------
	//  Guide d'utilisation
	// ---------------------------------------------------------------
	open_guide_dialog() {
		const d = new frappe.ui.Dialog({
			title: __('📖 Guide d\'utilisation — Suivi dettes client'),
			size: 'large',
			fields: [{ fieldtype: 'HTML', fieldname: 'guide', options: this.guide_html() }],
			primary_action_label: __('J\'ai compris'),
			primary_action: () => d.hide(),
		});
		d.show();
	}

	guide_html() {
		return `
		<div class="rp-guide">
			<p class="rp-guide-intro">
				Cette page regroupe les clients ayant des <b>paiements problématiques</b>
				(dettes, chèques et traites sans provision) à partir des
				<b>écritures de paiement</b>, et permet de les relancer par SMS et/ou Email.
			</p>

			<h4>1 · Comprendre le tableau</h4>
			<ul>
				<li><b>Dettes / Chèques / Traites</b> : montant restant dû par type de problème.</li>
				<li><b>Solde comptable</b> : tout ce que le client doit. <b>Seul le livré se relance</b> : une dette sur des produits
					pas encore livrés est marquée <b>📦 Pas livré</b>, n'est pas cochée et ne part pas dans les SMS / e-mails
					(on peut la cocher à la main). Le tableau est trié sur ce qui se relance.</li>
				<li><b>Qui relance</b> : pour un client hors B2B (pas Technicien, Quincaillerie, Compte Pro ni Pro Grand Rayon), une
					commande de plus de 500 DT livrés (seuil réglable dans Config Prime) est relancée par celui qui l'a créée
					(celles de Néjib et de Wassim par Salma) ; le reste, et tout client B2B, suit la règle d'avant
					(client affecté à la main, sinon son vendeur, sinon la personne réglée). Un client peut donc avoir deux
					personnes, chacune pour sa part.</li>
				<li><b>💸 Passé en perte</b> : un chèque ou une traite impayé passé en perte (écriture « Perte de non paiement ») n'est
					plus dû en comptabilité. Ces clients sont cachés ; la carte « Passé en perte » (ou « Relancé par ») les montre,
					sans les compter dans les totaux. On peut noter un appel 📞 ; pas de SMS / e-mail, il n'y a plus de montant dû.</li>
				<li><b>💸 Passer en perte</b> (direction seulement) : dans le détail d’un client, cochez les dettes de commande que
					l’on n’attend plus, puis « Passer en perte ». La fenêtre demande si la perte <b>compte</b> ou <b>ne compte pas</b>
					dans son profil de paiement, et un motif. Le client ne doit plus la somme ; il rejoint la carte « Passé en perte »,
					d’où « ↩ Remettre en dette » revient en arrière.</li>
				<li>Les indicateurs en haut résument le total global et le nombre de clients.</li>
				<li><b>⛔ Attention impayé</b> · Un chèque ou une traite rejeté présente encore un solde, même après un règlement partiel. Une perte clôturée affiche « passé en perte » sur la fiche.</li>
                <li><b>🟡 À surveiller</b> · Un titre rejeté a été intégralement régularisé ou un autre incident de paiement est suivi.</li>
                <li><b>🔴 Mauvais payeur</b> · Au moins deux échéances distinctes en retard au cours des 12 derniers mois. Chaque vente suit son accord de paiement.</li>
			</ul>

			<h4>2 · Filtrer</h4>
			<ul>
				<li><b>Recherche</b> : par nom de client.</li>
				<li><b>Groupe client</b> : limiter à un groupe (Pro, Technicien…).</li>
				<li><b>Type de dette</b> : n'afficher qu'un seul type de problème.</li>
			</ul>

			<h4>3 · Voir le détail d'un client</h4>
			<ul>
				<li>Bouton <b>Détails</b> : liste chaque paiement, sa date, la pièce (facture
					<b>FAC-…</b>), le document lié et son total.</li>
				<li>Une <b>note de tâche</b> peut apparaître :
					<span style="color:#b45309">⏳ transaction non finie</span> ou
					<span style="color:#dc2626">⚠️ tâche terminée à vérifier</span>.</li>
				<li>💬 Un <b>commentaire</b> qui explique une dette (justification saisie au comptage de la
					caisse, mot laissé sur la commande, la facture, la tâche ou le paiement) s'affiche sous la dette,
					avec son auteur et sa date.</li>
				<li>L'<b>historique des relances</b> du client (SMS, Email, appels et leur commentaire, et qui les a faits)
					s'affiche en bas du détail.</li>
				<li>Sans déplier : sous le nom du client, la <b>dernière relance</b> (📞 avec le commentaire pris au
					téléphone) et le <b>dernier commentaire</b> d'une dette (💬). Un clic dessus ouvre le détail.</li>
			</ul>

			<h4>4 · Relancer un ou plusieurs clients</h4>
			<ol>
				<li>Cochez les clients (ou utilisez <b>Relancer</b> sur une ligne).</li>
				<li>Choisissez le <b>canal</b> : SMS, Email, ou les deux.</li>
				<li>Le message est <b>pré-rempli</b> avec le détail des paiements — modifiable.</li>
				<li>Cliquez <b>Envoyer</b>. Chaque envoi est <b>tracé</b> dans l'historique du client.</li>
			</ol>

			<h4>5 · Relance téléphonique</h4>
			<ul>
				<li>Bouton <b>Tél.</b> : enregistrez un appel avec un commentaire.</li>
				<li>Cela crée une trace 📞 dans l'historique (date, utilisateur, note).</li>
			</ul>

			<h4>6 · Exporter</h4>
			<ul>
				<li>Menu <b>⋯ → Exporter Excel</b> : télécharge la liste affichée.</li>
			</ul>

			<p class="rp-guide-note">
				ℹ️ Les calculs se basent uniquement sur les <b>écritures de paiement</b>
				des comptes : Dettes, Chèques sans provision et Traites sans provision.
			</p>
		</div>`;
	}

	// ---------------------------------------------------------------
	//  Layout statique
	// ---------------------------------------------------------------
	render_layout() {
		this.$body.html(`
			<div class="rp-toolbar"></div>
			<div class="rp-kpis"></div>
			<div class="rp-resp-zone"></div>
			<div class="rp-surveiller-zone"></div>
			<div class="rp-selbar">
				<span class="rp-selcount">0 sélectionné(s)</span>
				<button class="btn btn-sm btn-light rp-clear-sel">Désélectionner</button>
				<button class="btn btn-sm btn-warning rp-relance-sel">📣 Préparer la relance</button>
			</div>
			<div class="rp-table-wrap">
				<table class="rp-table">
					<thead></thead>
					<tbody></tbody>
				</table>
			</div>
		`);

		this.$kpis = this.$body.find('.rp-kpis');
		this.$resp = this.$body.find('.rp-resp-zone');
		this.$resp.on('click', '.rp-resp[data-resp]', (e) => {
			const qui = String($(e.currentTarget).data('resp'));
			this.filtre_resp = this.filtre_resp === qui ? null : qui;
			this.render_responsables();
			this.apply_filters();
		});
		this.$surveiller = this.$body.find('.rp-surveiller-zone');
		// Cartes « Mauvais payeurs » (filtre le tableau) et « À surveiller » (ouvre la liste).
		this.$kpis.on('click', '.rp-kpi.mauvais', () => {
			this.paie_field.set_value(this.paie_field.get_value() === 'Mauvais payeur' ? '' : 'Mauvais payeur');
			this.apply_filters();
			this.render_kpis();
		});
		this.$kpis.on('click', '.rp-kpi.surv', () => {
			this.surveiller_ouvert = !this.surveiller_ouvert;
			this.render_kpis();
			this.render_surveiller();
		});
		this.$selbar = this.$body.find('.rp-selbar');
		this.$thead = this.$body.find('.rp-table thead');
		this.$tbody = this.$body.find('.rp-table tbody');
		this.$tbody.on('click', '.rp-factures-credit', (e) => {
			e.stopPropagation();
			frappe.route_options = {onglet_b2b:'conditions', factures_client:e.currentTarget.dataset.client};
			frappe.set_route('clients-b2b');
		});
		this.$tbody.on('click', '.rp-accord-btn, .rp-accord', (e) => {
			e.stopPropagation();
			if (!this.suivi.peut_affecter) return;
			const c = this.clients.find((x) => x.customer === $(e.currentTarget).closest('tr').attr('data-cust'));
			if (c) this.accord_client(c);
		});
		this.$tbody.on('click', '.rp-qui-edit', (e) => {
			e.stopPropagation();
			const cust = String($(e.currentTarget).closest('tr').data('cust'));
			const c = this.clients.find((x) => x.customer === cust);
			if (c) this.affecter_client(c);
		});

		this.$body.on('click', '.rp-clear-sel', () => this.clear_selection());
		this.$body.on('click', '.rp-relance-sel', () =>
			this.open_relance_dialog([...this.selected], this.selections_courantes([...this.selected]))
		);
	}

	// ---------------------------------------------------------------
	//  Chargement des données
	// ---------------------------------------------------------------
	load(conserver_selection = false) {
		const lecture = ++this.lecture;
		const args = {
			search: this.search_field.get_value() || null,
			customer_group: this.group_field.get_value() || null,
			debt_type: this.type_field.get_value() || null,
			// 💸 Les clients dont un impayé est passé en perte viennent aussi ; cachés tant qu'on ne demande pas à les voir.
			avec_pertes: 1,
		};
		this.$tbody.html(`<tr><td colspan="10" class="rp-empty">${__('Chargement…')}</td></tr>`);
		frappe.call({
			method: 'customization_app.api.get_relance_clients',
			args,
			callback: (r) => {
				if (lecture !== this.lecture) return;
				const data = r.message || { clients: [], kpi: {} };
				this.clients = data.clients || [];
				this.kpi = data.kpi || {};
				this.suivi = data.suivi || { responsables: [], jours: null, ras: null };
				if (!conserver_selection) this.selected.clear();
				else this.selected = new Set(this.clients.filter(c => this.selected.has(c.customer)).map(c => c.customer));
				this.update_selbar();
				this.render_kpis();
				this.render_responsables();
				this.apply_filters();
				this.load_badges(lecture);
				this.load_factures(lecture);
				this.load_retenues(lecture);
				this.load_perte_dette();
			},
		});
	}

	// 💸 Passer une dette en perte de non paiement (perte_dette) : le bouton n'existe que pour la direction, et le
	// serveur refait le contrôle. Lu une seule fois ; une panne ici laisse la page telle qu'avant.
	load_perte_dette() {
		if (this.perte_dette.lu) return;
		this.perte_dette.lu = true;
		frappe.call({ method: 'customization_app.perte_dette.contexte' })
			.then((r) => { this.perte_dette.peut = !!(r.message && r.message.peut); })
			.catch(() => {});
	}

	/** Le bouton du panneau de détail : il passe en perte les dettes COCHÉES. Rien pour qui n'est pas la direction. */
	perte_dette_bouton_html(nombre) {
		if (!this.perte_dette.peut) return '';
		return `<button class="rp-btn-mini rp-perte-dette" ${nombre ? '' : 'disabled'}
			title="${this.esc(__('Direction seulement : les dettes cochées ne sont plus attendues du client'))}">💸 ${__('Passer en perte')}</button>`;
	}

	/** Les dettes déjà passées en perte par la direction, dans le panneau du client, avec de quoi revenir en arrière. */
	perte_dette_detail_html(customer) {
		const c = (this.clients || []).find((x) => x.customer === customer);
		const pieces = ((c && c.perte && c.perte.pieces) || []).filter((x) => x.decision);
		if (!pieces.length) return '';
		const lignes = pieces.map((x) => `<div style="margin-top:3px">
			<b>${this.fmt(x.montant)}</b> · ${this.esc(x.reference_no || x.piece)} · ${this.esc(x.date)}
			· <b>${x.impact ? __('compte dans son profil de paiement') : __('ne compte pas dans son profil de paiement')}</b>
			${x.motif ? '· ' + this.esc(x.motif) : ''}
			${this.perte_dette.peut ? `<button class="rp-btn-mini rp-perte-defaire" data-decision="${this.esc(x.decision)}" data-montant="${this.fmt(x.montant)}">↩ ${__('Remettre en dette')}</button>` : ''}
		</div>`).join('');
		return `<p class="rp-dette-livree-detail"><b>💸 ${__('Dette passée en perte de non paiement')}</b>${lignes}</p>`;
	}

	/** La fenêtre de la direction : ce qui part en perte, le choix « compte / ne compte pas », le motif. */
	ouvrir_perte_dette(customer) {
		const pieces = Array.from(this.debt_sel[customer] || []);
		if (!pieces.length) { frappe.msgprint(__('Cochez d’abord les dettes à passer en perte.')); return; }
		frappe.call({ method: 'customization_app.perte_dette.apercu', args: { client: customer, pieces }, freeze: true }).then((r) => {
			const a = r.message || {};
			const ligne = (x) => `<tr><td>${this.esc(x.date)}</td><td>${this.esc((x.sur || []).map((s) => s.name).join(', ') || x.piece)}</td>
				<td style="text-align:right"><b>${this.fmt(x.montant)}</b></td></tr>`;
			const ecartees = (a.ecartees || []).length
				? `<div style="margin-top:8px;color:#92400e"><b>${__('Laissées de côté')}</b> :<br>${a.ecartees.map((x) => `${this.esc(x.piece)} — ${this.esc(x.raison || '')}`).join('<br>')}</div>` : '';
			if (!(a.dettes || []).length) {
				frappe.msgprint({ title: __('Rien à passer en perte'), indicator: 'orange', message: ecartees || __('Aucune dette de commande dans la sélection.') });
				return;
			}
			const d = new frappe.ui.Dialog({
				title: __('Passer en perte de non paiement'),
				fields: [
					{ fieldtype: 'HTML', options: `<div style="font-size:13px"><b>${this.esc(a.nom_client)}</b>
						<table class="table table-condensed" style="margin:6px 0"><tbody>${a.dettes.map(ligne).join('')}</tbody></table>
						<div style="font-size:15px">${__('Total passé en perte')} : <b>${this.tnd(a.total)}</b></div>
						<div style="color:#64748b;margin-top:4px">${__('Le client ne doit plus cette somme. Elle passe dans le compte « Perte de non paiement », à la date d’aujourd’hui.')}</div>
						${ecartees}</div>` },
					{ fieldname: 'impact', fieldtype: 'Select', label: __('Son profil de paiement'), reqd: 1,
						options: ['', __('Ne compte pas : on ne lui reproche rien'), __('Compte : il n’a pas payé')] },
					{ fieldname: 'motif', fieldtype: 'Small Text', label: __('Motif'), reqd: 1 },
				],
				primary_action_label: __('Passer en perte'),
				primary_action: (v) => {
					const impact = v.impact === __('Compte : il n’a pas payé') ? 1 : 0;
					d.disable_primary_action();
					frappe.call({
						method: 'customization_app.perte_dette.passer_en_perte', freeze: true,
						args: { client: customer, pieces: a.dettes.map((x) => x.piece), impact, motif: v.motif },
					}).then((rr) => {
						d.hide();
						const m = rr.message || {};
						frappe.show_alert({ message: __('{0} passés en perte', [this.tnd(m.total || 0)]), indicator: 'green' }, 7);
						this.apres_perte_dette(customer);
					}).catch(() => d.enable_primary_action());
				},
			});
			d.show();
		});
	}

	remettre_perte_en_dette(customer, decision, montant) {
		frappe.confirm(__('Remettre cette perte de {0} en dette du client ?', [montant]), () => {
			frappe.call({ method: 'customization_app.perte_dette.remettre_en_dette', args: { decision }, freeze: true }).then(() => {
				frappe.show_alert({ message: __('Perte remise en dette'), indicator: 'green' }, 7);
				this.apres_perte_dette(customer);
			});
		});
	}

	/** Après un passage en perte (ou son retour) : la liste, le détail du client et sa sélection repartent de zéro. */
	apres_perte_dette(customer) {
		delete this.details[customer];
		delete this.debt_sel[customer];
		this.load(true);
	}

	// 🧾 Factures demandées (facture_demandee) : qui attend une facture, et où elle en est. Une panne ici ne doit jamais
	// empêcher de relancer : la page reste telle qu'avant.
	load_factures(lecture) {
		frappe.call({ method: 'customization_app.facture_demandee.par_client', args: { clients: this.clients.map((c) => c.customer) } })
			.then((r) => {
				if (lecture !== this.lecture) return;
				this.factures = r.message || {};
				if (Object.keys(this.factures).length) this.apply_filters();
			}).catch(() => {});
	}

	// 🧾 Retenue à la source attendue (relance_retenue) : la dette qui vaut 1 % de sa commande / facture. Elle garde son
	// type ; la pastille dit seulement de demander le certificat, pas l'argent. Une panne ici ne change rien à la page.
	load_retenues(lecture) {
		this.retenues = {};
		frappe.call({ method: 'customization_app.relance_retenue.par_client', args: { clients: this.clients.map((c) => c.customer) } })
			.then((r) => {
				if (lecture !== this.lecture) return;
				this.retenues = r.message || {};
				if (Object.keys(this.retenues).length) { this.render_responsables(); this.apply_filters(); }
			}).catch(() => {});
	}

	/** 🧾 Les clients dont une dette est une retenue à la source attendue : {clients, montant}. */
	retenues_resume() {
		const l = (this.clients || []).filter((c) => (this.retenues[c.customer] || []).length);
		return { clients: l.length, montant: l.reduce((t, c) => t + this.retenues[c.customer].reduce((s, p) => s + (p.montant || 0), 0), 0) };
	}

	retenue_attendue_html(c) {
		const pieces = this.retenues[c.customer] || [];
		if (!pieces.length) return '';
		return pieces.map((p) => {
			const recu = !!p.certificat_recu;
			const [fond, encre] = recu ? ['#dcfce7', '#166534'] : ['#fef3c7', '#92400e'];
			const tete = `${__('Retenue à la source attendue')} · ${this.fmt(p.montant)}`;
			const suite = recu
				? __('Certificat reçu : cette dette s’efface toute seule au prochain passage.')
				: __('Le client a payé le reste : lui demander son certificat de retenue, pas l’argent. Dès que le certificat arrive, cette dette s’efface toute seule.');
			const titre = `${p.piece} · ${this.fmt(p.ttc)} TTC · ${this.fmt(p.montant)} = ${(100 * p.montant / p.ttc).toFixed(2).replace('.', ',')} %`;
			return `<div><span title="${this.esc(titre)}"
				style="display:inline-block;margin-top:3px;padding:1px 8px;border-radius:10px;font-size:11.5px;font-weight:600;white-space:normal;background:${fond};color:${encre}">🧾 ${tete}${recu ? ' · ✅' : ''}</span>
				<div style="font-size:11px;color:#64748b;white-space:normal;max-width:420px">→ ${this.esc(suite)}</div></div>`;
		}).join('');
	}

	// Deux réponses dans la pastille : la facture est-elle FAITE (son numéro), et est-elle ENVOYÉE. Ce qu'il reste à
	// faire est écrit dessous (pas seulement en infobulle : au téléphone il n'y en a pas).
	facture_demandee_html(c) {
		const lignes = this.factures[c.customer] || [];
		if (!lignes.length) return '';
		const jour = (d) => d ? frappe.datetime.str_to_user(String(d).slice(0, 10)) : '';
		return lignes.map((l) => {
			let signe, fond, encre, suite;
			const vert = ['✅', '#dcfce7', '#166534'], bleu = ['🕒', '#dbeafe', '#1e40af'], orange = ['📲', '#ffedd5', '#9a3412'], rouge = ['⛔', '#fee2e2', '#991b1b'];
			if (l.etat === 'Facture envoyée') {
				[signe, fond, encre] = vert;
				suite = (String(l.envoyee_a || '').startsWith('remise') ? __('remise au client') : __('envoyée')) + (l.envoyee_le ? ` ${__('le')} ${jour(l.envoyee_le)}` : '');
			} else if (l.etat === 'E-mail demandé par SMS') {
				[signe, fond, encre] = orange; suite = __('pas envoyée : e-mail demandé au client par SMS');
			} else if (l.etat === 'Coordonnées manquantes') {
				[signe, fond, encre] = rouge; suite = __('pas envoyée : pas d’e-mail');
			} else if (l.etat === 'Matricule fiscal manquant') {
				[signe, fond, encre] = rouge; suite = __('pas faite : matricule fiscal manquant');
			} else if (l.etat === 'Échec') {
				[signe, fond, encre] = rouge; suite = l.faite ? __('pas envoyée : à regarder') : __('pas faite : à regarder');
			} else {
				[signe, fond, encre] = bleu; suite = l.faite ? __('pas encore envoyée') : __('pas encore faite : elle part au passage du matin');
			}
			const tete = l.faite ? `${__('Facture n°')} ${this.esc(l.numero)} ${__('faite')}${l.facture_le ? ` ${__('le')} ${jour(l.facture_le)}` : ''}` : __('Facture demandée');
			const titre = [l.commande, l.facture, l.envoyee_a].filter(Boolean).join(' · ');
			const a_faire = l.a_faire && l.etat !== 'À facturer' ? `<div style="font-size:11px;color:#64748b;white-space:normal;max-width:420px">→ ${this.esc(l.a_faire)}</div>` : '';
			return `<div><a href="/app/facture-demandee/${encodeURIComponent(l.commande)}" target="_blank" rel="noopener" title="${this.esc(titre)}"
				style="display:inline-block;margin-top:3px;padding:1px 8px;border-radius:10px;font-size:11.5px;font-weight:600;text-decoration:none;white-space:normal;background:${fond};color:${encre}">🧾 ${tete} · ${signe} ${this.esc(suite)}</a>${a_faire}</div>`;
		}).join('');
	}

	// 🏷 Les badges de paiement des clients du tableau, et les clients « à surveiller ». Un badge ne doit jamais
	// empêcher de relancer : en cas de panne, la page reste telle qu'avant.
	load_badges(lecture) {
		const clients = this.clients.map((c) => c.customer);
		const M = 'customization_app.badges_client.';
		Promise.all([
			window.aw_badges.lire_liste(clients),
			frappe.call({ method: M + 'a_surveiller' }),
		]).then(([b, s]) => {
			if (lecture !== this.lecture) return;
			this.badges = b;
			this.surveiller = s.message || [];
			this.render_kpis();
			this.apply_filters();
			this.render_surveiller();
		}).catch(() => {});
	}

	badge_paiement(customer) {
		return ((this.badges[customer] || {}).paiement || {}).badge || '';
	}

	render_surveiller() {
		if (!this.surveiller_ouvert) { this.$surveiller.empty(); return; }
		const lignes = this.surveiller.map((c) => `<tr>
			<td>${this.lien_client(c.customer, c.customer_name || c.customer)} ${window.historique_bouton_html ? window.historique_bouton_html(c.customer) : ''}</td>
			<td>${c.customer_group ? `<span class="rp-grp">${this.esc(c.customer_group)}</span>` : ''}</td>
			<td>${this.esc(c.telephone || '')}</td>
			<td>${this.esc(c.detail || '')}</td></tr>`).join('');
		this.$surveiller.html(`<div class="rp-surveiller">
			<div class="titre">🟡 ${__('À surveiller')} — ${this.surveiller.length}
				<span>${__('Un rejet régularisé ou une échéance réglée en retard au cours des 12 derniers mois. Pas de bon de réduction sans la direction.')}</span></div>
			<table class="rp-table"><thead><tr><th>${__('Client')}</th><th>${__('Groupe')}</th><th>${__('Téléphone')}</th><th>${__('Pourquoi')}</th></tr></thead>
			<tbody>${lignes || `<tr><td colspan="4" class="rp-empty">${__('Aucun client à surveiller.')}</td></tr>`}</tbody></table></div>`);
	}

	// Filtrage côté client (rapide) + délègue au backend uniquement au load()
	apply_filters() {
		const s = (this.search_field.get_value() || '').trim().toLowerCase();
		const grp = this.group_field.get_value() || '';
		const type = this.type_field.get_value() || '';
		const paie = this.paie_field.get_value() || '';

		this.filtered = this.clients.filter((c) => {
			if (grp && c.customer_group !== grp) return false;
			if (this.filtre_resp !== null && !this.est_a(c, this.filtre_resp)) return false;
			if (this.perte_seule(c) && this.filtre_resp !== '__perte__') return false;
			if (paie && this.badge_paiement(c.customer) !== paie) return false;
			if (type === 'dettes' && c.dettes <= 0.009) return false;
			if (type === 'cheques' && c.cheques <= 0.009) return false;
			if (type === 'traites' && c.traites <= 0.009) return false;
			if (s) {
				const hay = `${c.customer_name} ${c.customer} ${c.telephone}`.toLowerCase();
				const chiffres = s.replace(/\D/g, '');
				const tel = String(c.telephone || '').replace(/\D/g, '');
				if (!hay.includes(s) && !(chiffres.length >= 3 && tel.includes(chiffres))) return false;
			}
			return true;
		});

		// Tri sur ce qui se RELANCE (dette livrée + à rapprocher) : un client tout « Pas livré » descend en bas.
		const cle = (c) => (c.relancable ?? c.total) || 0;
		this.filtered.sort((a, b) => (this.sort_desc ? cle(b) - cle(a) : cle(a) - cle(b)) || (b.total - a.total));
		this.render_table();
	}

	/** Le client est-il « à » cette personne : une de ses parts (grosse commande → son créateur, le reste → la règle
	 *  du client) ; « __pas_livre__ » : il a une dette sur des produits pas encore livrés. */
	est_a(c, qui) {
		if (qui === '__pas_livre__') return (c.pas_livre || 0) > 0.009;
		if (qui === '__perte__') return !!c.perte;
		if (qui === '__retenue__') return (this.retenues[c.customer] || []).length > 0;
		const parts = c.parts || [{ employee: c.responsable }];
		return parts.some((p) => String(p.employee || '') === qui);
	}

	// ---------------------------------------------------------------
	//  KPI cards
	// ---------------------------------------------------------------
	render_kpis() {
		const k = this.kpi;
		this.$kpis.html(`
			<div class="rp-kpi main"><div class="lbl">Solde comptable</div><div class="val">${this.tnd(k.total_a_relancer)}</div></div>
			<div class="rp-kpi clients"><div class="lbl">Clients concernés</div><div class="val">${k.nb_clients || 0}</div></div>
			<div class="rp-kpi dettes"><div class="lbl">Compte de dette</div><div class="val">${this.tnd(k.total_dettes)}</div></div>
			<div class="rp-kpi cheques"><div class="lbl">Chèques sans provision</div><div class="val">${this.tnd(k.total_cheques)}</div></div>
			<div class="rp-kpi traites"><div class="lbl">Traites sans provision</div><div class="val">${this.tnd(k.total_traites)}</div></div>
			${k.total_livre === undefined ? '' : `<div class="rp-kpi dettes"><div class="lbl">${__('À relancer')}</div><div class="val">${this.tnd(k.total_relancable ?? k.total_livre)}</div>
				<div class="sous">${__('Dette livrée')} : ${this.tnd(k.total_livre)}<br>${__('À rapprocher')} : ${this.tnd(k.total_a_rapprocher)}<br>📦 ${__('Pas livré')} : ${this.tnd(k.total_non_livre)} — ${__('ne se relance pas')}</div></div>`}
			${this.kpi_badges_html()}
		`);
	}

	// 👤 Résumé par responsable : sa dette à relancer, ses clients, combien attendent une relance.
	// Un clic sur une carte ne montre que ses clients ; un second clic les remontre tous.
	render_responsables() {
		const liste = (this.suivi && this.suivi.responsables) || [];
		if (this.resp_field) {
			const voulu = this.filtre_resp === null ? '' : this.filtre_resp === '' ? '__personne__' : this.filtre_resp;
			this.resp_field.df.options = [{ value: '', label: __('Tout le monde') }].concat(liste.map((r) => (
				{ value: r.employee || '__personne__', label: `${r.employee_name} (${r.clients})` })).concat(
				this.pas_livre_resume().clients ? [{ value: '__pas_livre__', label: `📦 ${__('Pas livré')} (${this.pas_livre_resume().clients})` }] : [],
				this.pertes_resume().clients ? [{ value: '__perte__', label: `💸 ${__('Passé en perte')} (${this.pertes_resume().clients})` }] : [],
				this.retenues_resume().clients ? [{ value: '__retenue__', label: `🧾 ${__('Retenue à la source attendue')} (${this.retenues_resume().clients})` }] : []));
			this.resp_field.refresh();
			if ((this.resp_field.get_value() || '') !== voulu) this.resp_field.$input.val(voulu);
		}
		if (!liste.length && !this.pertes_resume().clients) { this.$resp.empty(); return; }
		const jours = this.suivi.jours || 15;
		const cartes = liste.map((r) => {
			const actif = this.filtre_resp === String(r.employee || '') ? ' actif' : '';
			const retard = r.a_relancer
				? `<b class="rouge">${r.a_relancer} à relancer</b> (${this.tnd(r.dette_a_relancer)})${r.jamais ? ` · ${r.jamais} jamais relancé${r.jamais > 1 ? 's' : ''}` : ''}`
				: `<b class="vert">${__('tous relancés')}</b>`;
			return `<div class="rp-resp${actif}${r.employee ? '' : ' vide'}" data-resp="${this.esc(r.employee || '')}" title="${__('Cliquer pour ne voir que ses clients')}">
				<div class="nom">👤 ${this.esc(r.employee_name)}</div>
				<div class="val">${this.tnd(r.dette)}</div>
				<div class="sous">${r.clients} client${r.clients > 1 ? 's' : ''} · ${retard}</div></div>`;
		}).join('');
		const pl = this.pas_livre_resume();
		const pas_livre = pl.clients
			? `<div class="rp-resp pas-livre${this.filtre_resp === '__pas_livre__' ? ' actif' : ''}" data-resp="__pas_livre__" title="${__('Cliquer pour ne voir que ces clients')}">
				<div class="nom">📦 ${__('Pas livré')}</div><div class="val">${this.tnd(pl.montant)}</div>
				<div class="sous">${pl.clients} client${pl.clients > 1 ? 's' : ''} · ${__('dette sur des produits pas encore livrés : ne se relance pas')}</div></div>`
			: '';
		const pe = this.pertes_resume();
		const pertes = pe.clients
			? `<div class="rp-resp perte${this.filtre_resp === '__perte__' ? ' actif' : ''}" data-resp="__perte__" title="${__('Cliquer pour les montrer')}">
				<div class="nom">💸 ${__('Passé en perte')}</div><div class="val">${this.tnd(pe.montant)}</div>
				<div class="sous">${pe.clients} client${pe.clients > 1 ? 's' : ''} · ${this.filtre_resp === '__perte__' ? __('cliquer pour les cacher') : __('cachés de la liste : cliquer pour les montrer')}</div></div>`
			: '';
		const rt = this.retenues_resume();
		const attendues = rt.clients
			? `<div class="val">${this.tnd(rt.montant)}</div><div class="sous">${rt.clients} client${rt.clients > 1 ? 's' : ''} · ${__('dette de 1 % : certificat attendu')} · ${this.filtre_resp === '__retenue__' ? __('cliquer pour tout revoir') : __('cliquer pour les voir')}</div>`
			: '';
		const ras = this.suivi.ras || rt.clients
			? `<div class="rp-resp ras${this.filtre_resp === '__retenue__' ? ' actif' : ''}"${rt.clients ? ' data-resp="__retenue__"' : ''}><div class="nom">🧾 ${__('Retenues à la source')}</div>${attendues}
				${this.suivi.ras ? `<div class="sous">${__('Certificats réclamés par')} <b>${this.esc(this.suivi.ras.employee_name)}</b></div>` : ''}
				<div class="sous"><a href="/app/retenue-source-vente">${__('Voir les certificats manquants')}</a></div></div>`
			: '';
		const seuil = Number(this.suivi.seuil_createur) || 0;
		const regle = (seuil ? `${__('client hors B2B, commande de plus de')} ${this.seuil_txt()} ${__('livrés : celui qui l’a créée ;')} ` : '')
			+ __('sinon le client affecté à quelqu’un, sinon son vendeur, sinon la personne réglée — seul le livré se relance, tous les');
		this.$resp.html(`<div class="rp-resp-titre">👤 ${__('Qui relance')}
				<span>${regle} ${jours} ${__('jours')}</span></div>
			<div class="rp-resps">${cartes}${pas_livre}${pertes}${ras}</div>`);
	}

	/** 💸 Client montré pour sa seule perte (rien d'autre dû) : caché tant qu'on ne demande pas à voir les pertes. */
	perte_seule(c) {
		return !!c.perte && (c.total || 0) <= 0.009;
	}

	/** 💸 Les impayés passés en perte : {clients, montant}. */
	pertes_resume() {
		const l = (this.clients || []).filter((c) => c.perte);
		return { clients: l.length, montant: l.reduce((t, c) => t + (c.perte.montant || 0), 0) };
	}

	/** Pastille « Passé en perte » : le montant effacé, les chèques / traites et l'écriture de perte au survol. */
	perte_html(c) {
		const p = c.perte;
		if (!p) return '';
		const detail = (p.pieces || []).map((x) => `${x.piece}${x.reference_no ? ' (' + x.reference_no + ')' : ''} du ${x.date} : ${this.fmt(x.montant)} — ${x.je || __('dette passée en perte par la direction')}`).join(' ; ');
		return `<div><span class="rp-perte" title="${this.esc(__('Impayé passé en perte, plus dû en comptabilité') + ' : ' + detail)}">💸 ${__('Passé en perte')} ${this.fmt(p.montant)}</span></div>`;
	}

	/** 📦 Les clients qui ont une dette sur des produits pas encore livrés : {clients, montant}. */
	pas_livre_resume() {
		const p = (this.suivi && this.suivi.pas_livre) || null;
		if (p) return p;
		const l = (this.clients || []).filter((c) => (c.pas_livre || 0) > 0.009);
		return { clients: l.length, montant: l.reduce((t, c) => t + c.pas_livre, 0) };
	}

	// Cellule « Responsable » d'un client : qui doit le relancer, et depuis quand il ne l'a pas été.
	responsable_html(c) {
		if (c.responsable === undefined) return '';
		const qui = c.responsable_nom
			? `<div class="rp-qui">${this.esc(c.responsable_nom)}</div>`
			: `<div class="rp-qui" style="color:#b91c1c">${__('Personne')}</div>`;
		const j = c.jours_sans_relance;
		const quand = j === null || j === undefined ? __('jamais relancé') : j === 0 ? __('relancé aujourd’hui') : `${__('relancé il y a')} ${j} j`;
		const pourquoi = this.raison_txt(c);
		const crayon = this.suivi.peut_affecter
			? ` <button type="button" class="rp-qui-edit" title="${__('Affecter ce client à quelqu’un')}">✎</button>` : '';
		const affecte = c.responsable_raison === 'client' ? `<span class="rp-qui-main" title="${__('Affecté à la main')}">📌</span> ` : '';
		const sous = `<div class="rp-qui-sous ${c.a_relancer ? 'rouge' : 'vert'}" title="${this.esc(pourquoi)}">${quand}</div>`;
		const parts = c.parts || [];
		if (!parts.length && (c.pas_livre || 0) > 0.009) {
			return `<div class="rp-qui-ligne"><div class="rp-qui" style="color:#64748b">${__('Personne')}</div>${crayon}</div>
				<div class="rp-part-pourquoi">📦 ${__('Pas livré : rien à relancer')}</div>`;
		}
		if (parts.length > 1) {
			const lignes = parts.map((p) => `<div class="rp-part" title="${this.esc(this.part_txt(p, true))}"><b>${this.esc(p.nom || __('Personne'))}</b>
				<span class="m">· ${this.fmt(p.montant)}</span></div><div class="rp-part-pourquoi" title="${this.esc(this.part_txt(p, true))}">${this.esc(this.part_txt(p))}</div>`).join('');
			return `<div class="rp-qui-ligne">${affecte}<span class="rp-qui">${parts.length} ${__('personnes')}</span>${crayon}</div>${lignes}${sous}`;
		}
		const pourquoi_part = parts.length && (parts[0].commandes || []).length
			? `<div class="rp-part-pourquoi" title="${this.esc(this.part_txt(parts[0], true))}">${this.esc(this.part_txt(parts[0]))}</div>` : '';
		return `<div class="rp-qui-ligne">${affecte}${qui}${crayon}</div>${pourquoi_part}${sous}`;
	}

	/** Pourquoi cette personne relance cette part : la grosse commande qu'elle a créée (ou celle d'un créateur dont les
	 *  commandes lui sont confiées), et / ou le reste du client. Court sous le nom ; `long` (infobulle) : les numéros. */
	part_txt(p, long = false) {
		const cmd = p.commandes || [];
		const out = [];
		if (cmd.length) {
			const autres = (p.createurs_noms || []).filter((n, i) => (p.createurs || [])[i] !== p.employee).map((n) => String(n).split(' ')[0]);
			out.push(`${cmd.length} ${cmd.length > 1 ? __('commandes') : __('commande')} > ${this.seuil_txt()}`
				+ (autres.length ? ` ${__('de')} ${autres.join(', ')}` : ` ${__('créée(s) par lui/elle')}`)
				+ (long ? ` : ${cmd.join(', ')}` : ''));
		}
		if (p.regle_client) {
			const r = this.raison_txt({ responsable_raison: p.regle_client, vendeur: '' });
			out.push(cmd.length ? __('+ le reste du client') + (long && r ? ` (${r})` : '') : r);
		}
		return out.filter(Boolean).join(' ');
	}

	/** Le seuil des grosses commandes, en dinars ronds (« 1 000 DT »). */
	seuil_txt() {
		return `${Math.round(Number(this.suivi.seuil_createur) || 0).toLocaleString('fr-FR')} DT`;
	}

	// Politique de paiement (Config Prime) : ce client a une vente qui a dépassé le délai de son groupe.
	hors_regle_html(c) {
		return this.hors_regle_seul_html(c) + this.accord_html(c) + this.facture_demandee_html(c) + this.retenue_attendue_html(c) + (this.perte_seule(c) ? '' : this.dette_livree_resume_html(c));
	}

	// Le solde comptable reste la base des relances ; seuls les montants rattachés à un BL ont un âge de livraison.
	dette_livree_resume_html(c) {
		const v = c.dette_livree;
		if (!v) return '';
		const rattachee = this.badge_paiement(c.customer) === 'À rapprocher'
			&& v.total > 0 && v.total === v.livree && v.non_livree === 0 && v.a_rapprocher === 0
			&& v.livree_non_datee === 0 && !v.anomalies?.length
			&& v.livraisons?.length && v.livraisons.every(l => l.bl && l.jour);
		const titre = rattachee ? __('Dette livrée entièrement rattachée aux BL') : __('Dette livrée');
		return `<div class="rp-dette-livree-resume"><b>${titre} : ${this.tnd(v.livree)}</b>`
			+ (Number(v.non_livree) > 0.0005 ? `<br>${__('Non livrée')} : ${this.tnd(v.non_livree)}` : '')
			+ (Number(v.livree_non_datee) > 0.0005 ? `<br><span class="alerte">${__('Dont dette livrée sans BL daté')} : ${this.tnd(v.livree_non_datee)}</span>` : '')
			+ (Number(v.a_rapprocher) > 0.0005 ? `<br><span class="alerte">${__('Dette à attribuer')} : ${this.tnd(v.a_rapprocher)}</span>` : '')
			+ ((v.anomalies || []).length ? `<br><span class="alerte">${__('Affectation de la dette à vérifier dans les détails')}</span>` : '')
			+ '</div>';
	}

	dette_livree_detail_html(c) {
		const v = c && c.dette_livree;
		if (!v) return '';
		const jour = (d) => d ? this.esc(frappe.datetime.str_to_user(d)) : '—';
		const methode = (m) => this.esc(({ reference_bl: 'Référence BL explicite', facture_bl: 'Facture liée au BL', bl_unique: 'Seul BL de la commande', fifo: 'FIFO — livraisons les plus anciennes' })[m] || m || 'À vérifier');
		const lots = (v.livraisons || []).map((l) => {
			const s = l.situation;
			const etat = !s ? __('Règle non évaluée') : s.etat === 'hors'
				? (s.motif === 'impaye' ? __('Hors règle · impayé') : `${__('Hors règle')} · ${Number(s.retard) || 0} j`)
				: ({ suivi_facture: __('Délai suivi sur la facture'), couverte: __('Échéances couvertes'), delai: __('Délai en cours'), ok: s.type_profil === 'tiers' ? __('Couverture constatée') : __('Réglée dans le délai'), retard: s.type_profil === 'tiers' ? __('Retard constaté') : __('Réglée en retard'), a_rapprocher: __('À rapprocher'), non_livree: __('Non livrée'), sous_seuil: __('Sous le seuil d’alerte') })[s.etat] || __('À vérifier');
			const limites = s && s.type_profil === 'tiers' ? (s.echeances || []).map((e,i) => {
                const montant = s.echeances_fiables && e.montant_restant != null ? this.fmt(e.montant_restant) : __('À vérifier');
                const statut = ({couverte:__('Échéance couverte'),delai:__('Délai en cours'),hors:__('À régulariser'),a_rapprocher:__('À vérifier'),sous_seuil:__('Petit solde à régler')})[e.etat] || __('À vérifier');
                return `${i === 2 ? __('Solde') : '1/3'} : ${jour(e.limite)} · ${__('reste')} ${this.esc(montant)} · ${this.esc(statut)}`;
            }).join('<br>') || __('Échéances à vérifier') : s ? [s.limite ? `${__('Chèque ou traite à remettre')} : ${jour(s.limite)}` : '', s.limite_banque ? `${__('Banque')} : ${jour(s.limite_banque)}` : ''].filter(Boolean).join('<br>') : '';
			return `<tr><td>${this.puce_piece('Sales Order', l.commande)}</td><td>${this.puce_piece('Delivery Note', l.bl)}</td>
				<td>${jour(l.jour)}</td><td class="num">${this.fmt(l.montant)}</td>
				<td>${this.esc(l.nature || '')}${l.piece ? `<div>${this.esc(l.piece)}</div>` : ''}</td>
				<td>${methode(l.methode)}${l.preuve ? `<div>${this.esc(l.preuve)}</div>` : ''}</td><td>${limites || '—'}</td><td>${this.esc(etat)}</td></tr>`;
		}).join('');
		const anomalies = (v.anomalies || []).length ? `<ul class="rp-anomalies">${v.anomalies.map((a) => `<li>${this.esc(a)}</li>`).join('')}</ul>` : '';
		return `<details class="rp-dette-livree-detail"><summary>${__('Dette par livraison')} · ${__('livrée')} ${this.tnd(v.livree)}</summary>
			<p>${__('Part du solde comptable analysée')} : <b>${this.tnd(v.total)}</b> = ${__('livrée')} ${this.tnd(v.livree)} + ${__('non livrée')} ${this.tnd(v.non_livree)} + ${__('à rapprocher')} ${this.tnd(v.a_rapprocher)}.</p>
			<p>${__('Chaque montant livré suit son profil : date du BL ou fin du mois de livraison. Le non livré ne consomme pas de délai ; la part à rapprocher attend une attribution fiable. Les espèces sont encaissées à leur réception.')}</p>
			${anomalies}${lots ? `<table class="rp-detail-table"><thead><tr><th>${__('Commande')}</th><th>BL</th><th>${__('Livraison')}</th><th class="num">${__('Reste livré')}</th><th>${__('Dette / pièce')}</th><th>${__('Affectation')}</th><th>${__('Dates limites')}</th><th>${__('Situation')}</th></tr></thead><tbody>${lots}</tbody></table>` : `<p>${__('Aucune dette attribuée à une livraison.')}</p>`}
		</details>`;
	}

	// 🤝 Accord de paiement du client (ses délais à lui, avant la règle de son groupe). Le bouton n'apparaît que pour
	// ceux qui règlent Config Prime ; la pastille, pour tout le monde.
	accord_html(c) {
		const a = c.accord, peut = this.suivi.peut_affecter;
		if (a === undefined) return '';
		if (!a) return peut ? ` <button type="button" class="rp-accord-btn" title="${__('Poser un accord de paiement avec ce client')}">🤝</button>` : '';
		const fin = a.valable_jusqu_au ? ` · ${__('jusqu’au')} ${frappe.datetime.str_to_user(a.valable_jusqu_au)}` : '';
		const detail = a.type_profil === 'facture' ? a.libelle_profil : a.type_profil === 'tiers' ? `${a.remarque || ''} — ${a.libelle_profil || 'Trois échéances'} : 1/3, 1/3, solde à ${(a.delais_tranches || []).join(' / ')} jours depuis ${a.depart_delai === 'fin_mois' ? 'la fin du mois de livraison' : 'la livraison'}` : `${a.remarque || ''} — ${__('dette acceptée')} ${a.jours_dette} j`
			+ (a.jours_echeance ? `, ${__('chèque / traite en banque')} ${a.jours_echeance} j` : '')
			+ (a.accorde_par ? ` (${a.accorde_par}${a.accorde_le ? ', ' + frappe.datetime.str_to_user(a.accorde_le) : ''})` : '');
		return `<div><span class="rp-accord${a.actif ? '' : ' fini'}${peut ? ' clic' : ''}" title="${this.esc(detail)}">🤝 ${a.actif ? __('Accord') : __('Accord terminé')} · ${['facture','tiers'].includes(a.type_profil) ? this.esc(a.libelle_profil) : a.jours_dette + ' j'}${a.actif ? fin : ''}</span></div>`;
	}

	accord_client(c) {
		const a = c.accord, g = c.regle_groupe;
		if ([a, g].some(r => r && ['tiers','facture'].includes(r.type_profil))) {
			frappe.route_options = Object.assign({}, frappe.route_options, {onglet_b2b:'conditions'});
			frappe.set_route('clients-b2b');
			return;
		}
		const regle = g ? `${__('Règle de son groupe')} (${this.esc(c.customer_group || '')}) : ${g.jours_dette} ${__('jours de dette')}${g.jours_echeance ? `, ${__('chèque / traite en banque à')} ${g.jours_echeance} ${__('jours')}` : ''}.`
			: __('Son groupe de clients n’a pas de règle de paiement.');
		const d = new frappe.ui.Dialog({
			title: `🤝 ${__('Accord de paiement')} — ${c.customer_name}`,
			fields: [
				{ fieldtype: 'HTML', options: `<p class="text-muted" style="margin-bottom:10px">${regle} ${__('L’accord passe avant cette règle. Les délais se comptent depuis la livraison, y compris pour un client facturé au mois. Les espèces sont encaissées à leur réception.')}</p>` },
				{ fieldname: 'jours_dette', fieldtype: 'Int', label: __('Dette acceptée (jours)'), reqd: 1, default: a ? a.jours_dette : (g ? g.jours_dette : 30) },
				{ fieldname: 'jours_echeance', fieldtype: 'Int', label: __('Chèque / traite en banque au plus tard (jours)'), default: a ? a.jours_echeance : (g ? g.jours_echeance : 0),
					description: __('0 = pas de règle sur les chèques et les traites.') },
				{ fieldname: 'valable_jusqu_au', fieldtype: 'Date', label: __('Valable jusqu’au'), default: a ? a.valable_jusqu_au : '',
					description: __('Vide = sans fin. Après cette date, le client revient à la règle de son groupe.') },
				{ fieldname: 'remarque', fieldtype: 'Small Text', label: __('Ce qui a été convenu'), reqd: 1, default: a ? a.remarque : '' },
			],
			primary_action_label: a ? __('Enregistrer') : __('Poser l’accord'),
			primary_action: (v) => frappe.call({
				method: 'customization_app.politique_paiement.accorder', freeze: true,
				args: { customer: c.customer, jours_dette: v.jours_dette || 0, jours_echeance: v.jours_echeance || 0, valable_jusqu_au: v.valable_jusqu_au || '', remarque: v.remarque },
			}).then(() => { d.hide(); frappe.show_alert({ message: __('Accord enregistré'), indicator: 'green' }); this.load(); }),
		});
		if (a) {
			d.set_secondary_action_label(__('Retirer l’accord'));
			d.set_secondary_action(() => frappe.call({ method: 'customization_app.politique_paiement.retirer_accord', args: { customer: c.customer }, freeze: true })
				.then(() => { d.hide(); frappe.show_alert({ message: __('Le client revient à la règle de son groupe'), indicator: 'green' }); this.load(); }));
		}
		d.show();
	}

	hors_regle_seul_html(c) {
		const h = c.hors_regle;
		if (!h) return '';
		const quoi = `${__('Dette livrée hors règle')} : ${this.tnd(h.montant)} · ${h.ventes} ${h.ventes > 1 ? __('commandes concernées') : __('commande concernée')}`;
		const texte = `${__('Livré hors règle')} · ${this.tnd(h.montant)} · ` + (h.retard > 0 ? `${Number(h.retard)} j max.` : __('impayé'));
		return `<div><span class="rp-hors" title="${this.esc(quoi)} — ${c.accord && c.accord.actif ? __('délai de son accord de paiement dépassé') : __('délai de paiement de son groupe de clients dépassé')}${h.impaye ? ' ; ' + __('chèque ou traite impayé') : ''}">${texte}</span></div>`;
	}

	raison_txt(c) {
		return { client: __('affecté à la main'), confie: c.vendeur ? `${__('client de')} ${c.vendeur}` : __('client confié'), vendeur: __('son vendeur'),
			createur: __('a créé la grosse commande'), createur_confie: __('grosse commande confiée'),
			sans_vendeur: __('client sans vendeur'), vendeur_parti: `${__('vendeur')} ${c.vendeur} ${__('sans fiche active')}` }[c.responsable_raison] || '';
	}

	// ✎ Affecter un client à une personne (dette et retenue à la source). « Revenir à la règle » retire
	// l'affectation : le client retourne à son vendeur ou à la personne réglée dans Config Prime.
	affecter_client(c) {
		const d = new frappe.ui.Dialog({
			title: `${__('Qui relance')} ${c.customer_name}`,
			fields: [
				{ fieldtype: 'HTML', options: `<p class="text-muted" style="margin-bottom:10px">${__('Aujourd’hui')} : <b>${this.esc(c.responsable_nom || __('personne'))}</b>${this.raison_txt(c) ? ` (${this.esc(this.raison_txt(c))})` : ''}. ${__('La personne choisie relance sa dette et réclame ses certificats de retenue.')}</p>` },
				{ fieldname: 'employee', fieldtype: 'Link', options: 'Employee', label: __('Relancé par'), reqd: 1,
					default: c.responsable_raison === 'client' ? c.responsable : '', get_query: () => ({ filters: { status: 'Active' } }) },
			],
			primary_action_label: __('Affecter'),
			primary_action: (v) => envoyer(v.employee),
		});
		const envoyer = (employee) => frappe.call({
			method: 'customization_app.relance_responsable.affecter', args: { customer: c.customer, employee: employee || '' }, freeze: true,
		}).then(() => {
			d.hide();
			frappe.show_alert({ message: employee ? __('Client affecté') : __('Le client revient à la règle'), indicator: 'green' });
			this.load();
		});
		if (c.responsable_raison === 'client') d.set_secondary_action_label(__('Revenir à la règle')), d.set_secondary_action(() => envoyer(''));
		d.show();
	}

	// Le compteur reprend le badge de paiement enregistré sur la fiche.
	kpi_badges_html() {
		const mauvais = this.clients.filter((c) => !this.perte_seule(c) && this.badge_paiement(c.customer) === 'Mauvais payeur');
		const somme = mauvais.reduce((t, c) => t + (c.total || 0), 0);
		const filtre = this.paie_field && this.paie_field.get_value() === 'Mauvais payeur';
		return `
			<div class="rp-kpi mauvais ${filtre ? 'actif' : ''}" title="${__('Cliquer pour ne voir qu’eux')}"><div class="lbl">🔴 ${__('Mauvais payeurs')}</div>
				<div class="val">${mauvais.length}</div><div class="sous">${this.tnd(somme)}</div></div>
			<div class="rp-kpi surv ${this.surveiller_ouvert ? 'actif' : ''}" title="${__('Cliquer pour voir la liste')}"><div class="lbl">🟡 ${__('À surveiller')}</div>
				<div class="val">${this.surveiller.length}</div><div class="sous">${__('clients à suivre')}</div></div>`;
	}

	// ---------------------------------------------------------------
	//  Tableau principal
	// ---------------------------------------------------------------
	render_table() {
		const allChecked =
			this.filtered.length > 0 &&
			this.filtered.every((c) => this.selected.has(c.customer));

		this.$thead.html(`
			<tr>
				<th style="width:34px"><input type="checkbox" class="rp-check-all" ${allChecked ? 'checked' : ''}></th>
				<th>Client</th>
				<th>Groupe</th>
				<th>Responsable</th>
				<th>Téléphone</th>
				<th class="num">Dettes</th>
				<th class="num">Chèques</th>
				<th class="num">Traites</th>
				<th class="num rp-th-sort" title="${__('Trié sur ce qui se relance : dette livrée + à rapprocher. Le pas livré ne se relance pas.')}">Solde comptable ${this.sort_desc ? '▼' : '▲'}</th>
				<th style="width:160px">Actions</th>
			</tr>
		`);

		if (!this.filtered.length) {
			this.$tbody.html(`<tr><td colspan="10" class="rp-empty">${__('Aucun client à relancer.')}</td></tr>`);
		} else {
			const rows = this.filtered
				.map((c) => {
					const checked = this.selected.has(c.customer) ? 'checked' : '';
					const phone = c.telephone
						? this.esc(c.telephone)
						: `<span class="rp-no-phone">— manquant —</span>`;
					const ouvert = this.expanded.has(c.customer);
					return `
					<tr data-cust="${this.esc(c.customer)}" class="${ouvert ? 'rp-open' : ''}${this.rien_a_relancer(c) || this.perte_seule(c) ? ' rp-row-pas-livre' : ''}">
						<td><input type="checkbox" class="rp-row-check" ${checked}></td>
						<td>${this.lien_client(c.customer, c.customer_name)} ${window.historique_bouton_html ? window.historique_bouton_html(c.customer) : ''}${this.hors_regle_html(c)}
							${window.aw_badges ? window.aw_badges.pastilles(this.badges[c.customer], false, c.customer, c.customer_name,
								this.badge_paiement(c.customer) === 'À rapprocher' ? __('Échéances de paiement') : '') : ''}${this.resume_client(c)}</td>
						<td>${c.customer_group ? `<span class="rp-grp">${this.esc(c.customer_group)}</span>` : ''}</td>
						<td>${this.responsable_html(c)}</td>
						<td>${phone}</td>
						<td class="num rp-amt-dettes">${c.dettes > 0.009 ? this.fmt(c.dettes) : '—'}</td>
						<td class="num rp-amt-cheques">${c.cheques > 0.009 ? this.fmt(c.cheques) : '—'}</td>
						<td class="num rp-amt-traites">${c.traites > 0.009 ? this.fmt(c.traites) : '—'}</td>
						<td class="num rp-amt-total">${this.fmt(c.total)}${this.relancer_html(c)}${this.perte_html(c)}</td>
						<td>
							<button class="rp-btn-mini rp-detail">${ouvert ? '▾' : '▸'} Détails</button>
							${this.perte_seule(c) ? '' : '<button class="rp-btn-mini rp-relance-one">📣 Relancer</button>'}
							<button class="rp-btn-mini rp-relance-tel">📞 Tél.</button>
						</td>
					</tr>
					${ouvert ? this.detail_row_html(c.customer) : ''}`;
				})
				.join('');
			this.$tbody.html(rows);
			// Un panneau déplié mais pas encore chargé demande ses lignes maintenant.
			this.expanded.forEach((cust) => {
				if (!this.details[cust]) this.load_detail(cust);
				this.load_historique(cust);
			});
		}

		this.bind_table_events();
	}

	/** Le nom du client, lien vers sa fiche (nouvel onglet : la liste, ses filtres et ses panneaux restent ouverts). */
	lien_client(customer, nom) {
		return `<a class="rp-fiche" href="/app/customer/${encodeURIComponent(customer)}" target="_blank" rel="noopener"
			title="${__('Ouvrir la fiche client')}"><b>${this.esc(nom)}</b></a>`;
	}

	/** Tout « Pas livré » : le client reste dans la liste, grisé, sans rien à relancer. */
	rien_a_relancer(c) {
		return c.relancable !== undefined && c.relancable <= 0.009 && (c.pas_livre || 0) > 0.009;
	}

	/** Sous le solde comptable, quand une part ne se relance pas : la part « Pas livré » et ce qui reste à relancer
	 *  (dette livrée + à rapprocher). Rien quand tout se relance. */
	relancer_html(c) {
		if (c.relancable === undefined || (c.pas_livre || 0) <= 0.009) return '';
		return `<div><span class="rp-pas-livre" title="${__('Dette sur des produits pas encore livrés : on ne la relance pas')}">📦 ${__('Pas livré')} ${this.fmt(c.pas_livre)}</span></div>
			<div class="rp-amt-relancer">${__('à relancer')} : ${c.relancable > 0.009 ? this.fmt(c.relancable) : '—'}</div>`;
	}

	bind_table_events() {
		// Retire systématiquement les anciens écouteurs pour éviter qu'ils
		// s'accumulent à chaque rendu (sinon "Détails" ouvrait N fenêtres).
		this.$thead.off('.rp');
		this.$tbody.off('.rp');

		this.$thead.on('change.rp', '.rp-check-all', (e) => {
			const on = e.target.checked;
			this.filtered.forEach((c) => {
				if (on) this.selected.add(c.customer);
				else this.selected.delete(c.customer);
			});
			this.render_table();
			this.update_selbar();
		});

		this.$thead.on('click.rp', '.rp-th-sort', () => {
			this.sort_desc = !this.sort_desc;
			this.apply_filters();
		});

		this.$tbody.on('change.rp', '.rp-row-check', (e) => {
			const cust = $(e.target).closest('tr').data('cust');
			if (e.target.checked) this.selected.add(cust);
			else this.selected.delete(cust);
			this.update_selbar();
		});

		this.$tbody.on('click.rp', '.rp-detail, .rp-mini', (e) => {
			const cust = $(e.target).closest('tr').data('cust');
			this.toggle_detail(cust);
		});

		this.$tbody.on('click.rp', '.rp-encaisser-impaye', (e) => {
			const $b = $(e.currentTarget);
			customization_app.encaisser_impaye({
				client: $b.attr('data-client'), piece: $b.attr('data-piece'),
				on_success: () => { this.oublier_detail(); this.load(); },
			});
		});

		this.$tbody.on('click.rp', '.rp-relance-one', (e) => {
			const cust = $(e.target).closest('tr').data('cust');
			this.open_relance_dialog([cust]);
		});

		// --- à l'intérieur d'un panneau déplié -------------------------------------------
		this.$tbody.on('change.rp', '.rp-debt-check', (e) => {
			const cust = $(e.target).closest('tr.rp-detail-row').attr('data-cust');
			const piece = $(e.target).data('piece');
			const sel = this.debt_sel[cust] || (this.debt_sel[cust] = new Set());
			if (e.target.checked) sel.add(piece);
			else sel.delete(piece);
			this.refresh_detail(cust);
		});

		this.$tbody.on('change.rp', '.rp-debt-all', (e) => {
			const cust = $(e.target).closest('tr.rp-detail-row').attr('data-cust');
			const dettes = this.dettes_de(this.details[cust]).map((x) => x.voucher_no);
			this.debt_sel[cust] = new Set(e.target.checked ? dettes : []);
			this.refresh_detail(cust);
		});

		this.$tbody.on('click.rp', '.rp-relance-dettes', (e) => {
			const cust = $(e.target).closest('tr.rp-detail-row').attr('data-cust');
			const sel = Array.from(this.debt_sel[cust] || []);
			if (!sel.length) {
				frappe.msgprint(__('Aucune dette sélectionnée pour ce client.'));
				return;
			}
			this.open_relance_dialog([cust], { [cust]: sel });
		});

		this.$tbody.on('click.rp', '.rp-perte-dette', (e) => {
			this.ouvrir_perte_dette($(e.target).closest('tr.rp-detail-row').attr('data-cust'));
		});

		this.$tbody.on('click.rp', '.rp-perte-defaire', (e) => {
			const $b = $(e.currentTarget);
			this.remettre_perte_en_dette($b.closest('tr.rp-detail-row').attr('data-cust'), $b.attr('data-decision'), $b.attr('data-montant'));
		});

		this.$tbody.on('click.rp', '[data-act="ouvrir"]', (e) => {
			e.preventDefault();
			const $a = $(e.currentTarget);
			this.ouvrir_piece($a.data('doctype'), $a.data('name'));
		});

		this.$tbody.on('click.rp', '.rp-relance-tel', (e) => {
			const cust = $(e.target).closest('tr').data('cust');
			this.open_relance_tel(cust);
		});
	}

	/** Sous le nom : la DERNIÈRE relance (avec le commentaire pris au téléphone) et le dernier
	 *  commentaire qui explique une dette. Un clic déplie le client pour tout lire. */
	resume_client(c) {
		const icons = { 'Téléphone': '📞', SMS: '📱', Email: '✉️' };
		let html = '';
		const r = c.derniere_relance;
		if (r) {
			const texte = `${r.type} ${r.date.slice(0, 10)} · ${r.par}${r.note ? ' — ' + r.note : ''}`;
			html += `<div class="rp-mini" title="${this.esc(texte)}">${icons[r.type] || '🔔'} ${this.esc(r.date.slice(0, 10))}
				· ${this.esc(r.par)}${r.note ? ` — ${this.esc(r.note)}` : ''}${r.nb > 1 ? `<span class="n">${r.nb} relances</span>` : ''}</div>`;
		}
		const k = c.commentaires;
		if (k && k.dernier) {
			const d = k.dernier;
			html += `<div class="rp-mini cmt" title="${this.esc(d.par + ' · ' + d.le + ' — ' + d.texte)}">💬 ${this.esc(d.le.slice(0, 10))}
				· ${this.esc(d.par)} — ${this.esc(d.texte)}${k.nb > 1 ? `<span class="n">${k.nb}</span>` : ''}</div>`;
		}
		return html;
	}

	clear_selection() {
		this.selected.clear();
		this.render_table();
		this.update_selbar();
	}

	update_selbar() {
		const n = this.selected.size;
		this.$selbar.toggleClass('show', n > 0);
		this.$selbar.find('.rp-selcount').text(`${n} sélectionné(s)`);
	}

	// ---------------------------------------------------------------
	//  Détail dépliable SOUS le client
	//
	//  ⚠️ IL ÉTAIT DANS UNE FENÊTRE, ET LA FENÊTRE CACHAIT LA LISTE. Comparer deux clients
	//  demandait d'ouvrir, lire, fermer, rouvrir. Déplié sous sa ligne, le détail se lit à côté
	//  des autres, plusieurs à la fois, et l'écran garde son tri et ses filtres.
	// ---------------------------------------------------------------
	/** Le détail, la sélection de dettes et l'historique se vident ENSEMBLE : ils décrivent tous
	 *  le même jeu de lignes, et n'en périmer qu'une partie est ce qui fabrique les incohérences. */
	oublier_detail() {
		this.details = {};
		this.debt_sel = {};
		this.histo = {};
	}

	toggle_detail(customer) {
		if (this.expanded.has(customer)) this.expanded.delete(customer);
		else this.expanded.add(customer);
		this.render_table();
	}

	load_detail(customer) {
		frappe.call({
			method: 'customization_app.api.get_relance_detail',
			args: { customer },
			callback: (r) => {
				const rows = r.message || [];
				this.details[customer] = rows;
				// Tout est coché à l'ouverture : relancer sur TOUT est le geste courant, décocher
				// est l'exception. L'inverse obligerait à cocher six cases pour le cas normal.
				if (!this.debt_sel[customer]) {
					// 📦 Sauf la dette sur des produits pas encore livrés : elle ne se relance pas (on peut la cocher).
					this.debt_sel[customer] = new Set(this.dettes_de(rows).filter((x) => !x.pas_livre).map((x) => x.voucher_no));
				}
				this.refresh_detail(customer);
			},
		});
	}

	/** Les lignes qui constituent une DETTE : débit net positif. Un crédit est un règlement déjà
	 *  reçu — il se lit dans le détail, mais on ne relance personne dessus. */
	dettes_de(rows) {
		return (rows || []).filter((x) => (x.restant_impaye ?? ((x.debit || 0) - (x.credit || 0))) > 0.009);
	}

	detail_row_html(customer) {
		return `<tr class="rp-detail-row" data-cust="${this.esc(customer)}">
			<td></td><td colspan="9"><div class="rp-panneau">${this.detail_html(customer)}</div></td>
		</tr>`;
	}

	/** ⚠️ PAS DE SÉLECTEUR CONSTRUIT AVEC LE NOM DU CLIENT. Les identifiants réels contiennent des
	 *  apostrophes (« LIMPID'EAU ») et rien n'interdit un guillemet : un `[data-cust="…"]` bricolé
	 *  à la main casse ou, pire, désigne la mauvaise ligne. On compare la valeur, on ne l'injecte
	 *  pas. `attr` et non `data` : jQuery convertirait un identifiant numérique en nombre, et la
	 *  comparaison stricte échouerait sans rien dire. */
	refresh_detail(customer) {
		const $cell = this.$tbody
			.find('tr.rp-detail-row')
			.filter((i, el) => $(el).attr('data-cust') === customer)
			.find('.rp-panneau');
		if ($cell.length) $cell.html(this.detail_html(customer));
	}

	// ⚠️ LE BOUTON DU PANNEAU NE PORTE PAS LA CLASSE `rp-relance-sel`. C'est celle du bouton de la
	// barre groupée, dont l'écouteur est délégué sur TOUT le corps de la page : le même nom ici
	// déclenchait les deux relances d'un seul clic, et deux fenêtres se superposaient.
	//
	// ⚠️ ET AUCUN BACKTICK DANS CE QUI SUIT — commentaires compris. Le gabarit est un template
	// literal : un accent grave le referme et casse le fichier, exactement comme une apostrophe
	// droite casse un gabarit de Page Desk.
	detail_html(customer) {
		const rows = this.details[customer];
		const factures = this.suivi.peut_affecter ? `<button type="button" class="btn btn-default btn-xs rp-factures-credit" data-client="${this.esc(customer)}">Voir ses échéances sur facture</button>` : '';
		const paiement = this.badges[customer]?.paiement;
		const motif = paiement?.badge === 'À rapprocher' && paiement.detail
			? `<p class="rp-dette-livree-detail"><b>${__('Échéances de paiement à vérifier')}</b><br>${this.esc(paiement.detail)}</p>` : '';
		const ventilation = factures + motif + this.dette_livree_detail_html(this.clients.find((c) => c.customer === customer))
			+ this.perte_dette_detail_html(customer);
		if (!rows) return ventilation + `<div class="rp-empty">${__('Chargement…')}</div>`;
		if (!rows.length) return ventilation + `<div class="rp-empty">${__('Aucune écriture.')}</div>`;

		const sel = this.debt_sel[customer] || new Set();
		const dettes = this.dettes_de(rows);
		const total = dettes
			.filter((x) => sel.has(x.voucher_no))
			.reduce((s, x) => s + (x.restant_impaye ?? ((x.debit || 0) - (x.credit || 0))), 0);
		const toutes = dettes.length > 0 && dettes.every((x) => sel.has(x.voucher_no));

		const body = rows
			.map((x) => {
				const net = (x.debit || 0) - (x.credit || 0);
				const relancable = (x.restant_impaye ?? net) > 0.009;
				// Une ligne de crédit n'est pas une dette : pas de case, et on dit pourquoi.
				const case_ = relancable
					? `<input type="checkbox" class="rp-debt-check" data-piece="${this.esc(x.voucher_no)}"
					          ${sel.has(x.voucher_no) ? 'checked' : ''}>`
					: `<span class="rp-menu" title="${__('Règlement reçu — rien à relancer')}">·</span>`;
				const refs =
					(x.references || [])
						.map((ref) => this.puce_piece(ref.reference_doctype, ref.reference_name))
						.join(' ') || '<span class="rp-no-phone">—</span>';
				// ⚠️ LES ALERTES RESTENT ACCROCHÉES À LEUR DETTE. Remontées en tête du panneau,
				// elles ne disaient plus DE QUELLE pièce elles parlaient — et c'est justement ce
				// qu'il faut savoir avant de décider si on relance sur celle-là.
				const notes = this.render_task_notes(x.tasks || []) + this.render_commentaires(x.commentaires || [])
					+ this.render_relances_de_la_dette(customer, x.voucher_no);
				const noteRow = notes
					? `<tr class="rp-note-row"><td></td><td colspan="8">${notes}</td></tr>`
					: '';
				return `
				<tr class="${relancable && !sel.has(x.voucher_no) ? 'rp-ecartee' : ''}">
					<td style="width:28px">${case_}</td>
					<td>${this.esc(x.posting_date)}</td>
					<td>${this.esc(x.account_label)}</td>
					<td>${this.puce_piece(x.voucher_type || 'Payment Entry', x.voucher_no)}</td>
					<td class="num">${x.debit ? this.fmt(x.debit) : '—'}</td>
					<td class="num">${x.credit ? this.fmt(x.credit) : '—'}</td>
					<td class="num">${this.fmt(x.balance)}</td>
					<td>${this.esc(x.docstatus)}</td>
					<td style="max-width:260px;font-size:11px;color:#64748b">
						${x.restant_impaye > 0 ? `<button class="rp-btn-mini rp-encaisser-impaye"
							data-client="${this.esc(customer)}" data-piece="${this.esc(x.voucher_no)}">
							${__('Régulariser')} (${this.fmt(x.restant_impaye)})</button><br>` : ''}
						${x.pas_livre ? `<span class="rp-pas-livre" title="${__('Commande pas encore livrée : cette dette ne se relance pas')}">📦 ${__('Pas livré')}</span><br>` : ''}${refs}${x.remarks ? `<div>${this.esc(x.remarks)}</div>` : ''}
					</td>
				</tr>${noteRow}`;
			})
			.join('');

		return `
			${ventilation}
			<div class="rp-panneau-barre">
				<label><input type="checkbox" class="rp-debt-all" ${toutes ? 'checked' : ''}>
					${__('Toutes les dettes comptables')}</label>
				<span class="rp-panneau-total">${sel.size}/${dettes.length} ${__('dette(s)')}
					· <b>${this.tnd(total)}</b></span>
				<span style="flex:1"></span>
				${this.perte_dette_bouton_html(sel.size)}
				<button class="rp-btn-mini rp-relance-dettes" ${sel.size ? '' : 'disabled'}>
					📣 ${__('Relancer la sélection')}</button>
			</div>
			<table class="rp-detail-table">
				<thead><tr>
					<th></th><th>Date</th><th>Compte</th><th>Pièce</th>
					<th class="num">Débit</th><th class="num">Crédit</th><th class="num">Solde</th>
					<th>Statut</th><th>Pièces liées & remarque</th>
				</tr></thead>
				<tbody>${body}</tbody>
			</table>
			<div class="rp-detail-histo">${
				this.histo[customer] === undefined
					? `<div class="rp-empty" style="padding:10px">${__('Chargement de l\'historique…')}</div>`
					: this.render_historique(this.histo[customer])
			}</div>`;
	}

	/** Une pièce cliquable : ouvre le document dans une fenêtre, sans quitter le tableau. */
	puce_piece(doctype, nom) {
		if (!nom) return '';
		return `<a class="rp-ref" data-act="ouvrir" data-doctype="${this.esc(doctype)}"
		           data-name="${this.esc(nom)}">${this.esc(nom)}</a>`;
	}

	ouvrir_piece(doctype, nom) {
		frappe
			.require('/assets/customization_app/js/ouvrir_document.js')
			.then(() =>
				customization_app.ouvrir_document(doctype, nom, {
					// Corriger un paiement change les montants du tableau : on relit tout, et on
					// oublie le détail en cache pour qu'il se recharge sur les nouvelles valeurs.
					//
					// ⚠️ LA SÉLECTION DE DETTES S'OUBLIE AVEC LE DÉTAIL. Garder l'ancienne devant
					// des lignes rechargées laisserait une dette NOUVELLE décochée en silence :
					// elle n'était pas dans le jeu d'avant, donc pas dans la sélection d'avant.
					a_la_fermeture: () => {
						this.oublier_detail();
						this.load();
					},
				})
			);
	}

	/** Les relances qui ont porté sur CETTE dette (appel avec son commentaire, SMS, e-mail) : la plus récente
	 *  d'abord, trois au plus — le reste est dans l'historique du client, en bas du panneau. */
	render_relances_de_la_dette(customer, piece) {
		const icons = { 'Téléphone': '📞', SMS: '📱', Email: '✉️' };
		const l = (this.histo[customer] || []).filter((h) => (h.dettes || []).some((x) => x.piece === piece));
		if (!l.length) return '';
		return l.slice(0, 3).map((h) => `<div class="rp-relance-dette">${icons[h.type] || '🔔'} ${this.esc(h.date)}
			· ${this.esc(h.par || '')}${h.note ? ` — ${this.esc(h.note)}` : ''}</div>`).join('')
			+ (l.length > 3 ? `<div class="rp-relance-dette m">+ ${l.length - 3} ${__('autres relances sur cette dette')}</div>` : '');
	}

	/** Les commentaires qui expliquent la dette : justification saisie au comptage de la caisse,
	 *  mot laissé sur la commande, la facture, la tâche ou le paiement. */
	render_commentaires(liste) {
		return (liste || [])
			.map((c) => `<div class="rp-note rp-note-cmt">💬 <span class="qui">${this.esc(c.par)}</span>
				· ${this.esc(c.le)} — ${this.esc(c.texte)} ${this.puce_piece(c.doctype, c.name)}</div>`)
			.join('');
	}

	// ---------------------------------------------------------------
	//  Notes de vérification basées sur les Tâches de travail liées
	// ---------------------------------------------------------------
	render_task_notes(tasks) {
		if (!tasks || !tasks.length) return '';
		return tasks
			.map((t) => {
				const type = t.type || __('Intervention');
				const link = `<a href="/app/tache-de-travail/${encodeURIComponent(
					t.name
				)}" target="_blank">${this.esc(t.name)}</a>`;

				if (t.status === 'Open') {
					return `<div class="rp-note rp-note-open">⏳ ${__(
						'Transaction non finie'
					)} — ${__('tâche de travail')} <b>${this.esc(type)}</b> ${__(
						'est prévue'
					)} ${
						t.starts_on ? `(${this.esc(t.starts_on)})` : ''
					} · ${link}</div>`;
				}
				if (t.status === 'Completed') {
					const dateFin = t.ends_on || t.starts_on || '';
					return `<div class="rp-note rp-note-done">⚠️ ${__('tâche de travail')} <b>${this.esc(
						type
					)}</b> ${__('terminée')}${
						dateFin ? ` ${__('le')} ${this.esc(dateFin)}` : ''
					} — ${__('merci de vérifier l\'état')} · ${link}</div>`;
				}
				// Cancelled ou autre : info neutre
				return `<div class="rp-note rp-note-neutral">ℹ️ ${__('tâche')} <b>${this.esc(
					type
				)}</b> — ${this.esc(t.status)} · ${link}</div>`;
			})
			.join('');
	}

	// ---------------------------------------------------------------
	//  Relance téléphonique (saisie d'un commentaire, traçabilité)
	// ---------------------------------------------------------------
	/** L'appel porte sur des DETTES (04/12/2026) : la fenêtre liste celles du client, cochées comme dans son
	 *  panneau (toutes par défaut) ; on décoche celles dont on n'a pas parlé. La trace garde ces dettes et la
	 *  dette totale du jour — le serveur relit les montants, l'écran n'envoie que les n° de pièce. */
	open_relance_tel(customer) {
		const client = this.clients.find((c) => c.customer === customer);
		const title = client ? client.customer_name : customer;
		const d = new frappe.ui.Dialog({
			title: __('Relance téléphonique — {0}', [title]),
			fields: [
				{
					fieldname: 'tel_info',
					fieldtype: 'HTML',
					options: client && client.telephone
						? `<div style="margin-bottom:8px">📱 <b>${this.esc(client.telephone)}</b></div>`
						: `<div style="margin-bottom:8px;color:#dc2626">📱 ${__('Téléphone manquant')}</div>`,
				},
				{ fieldname: 'dettes', fieldtype: 'HTML' },
				{
					fieldname: 'commentaire',
					label: __('Commentaire de l\'appel'),
					fieldtype: 'Small Text',
					reqd: 1,
					description: __('Ex : Client promet de régler avant le 30/06.'),
				},
				{ fieldname: 'histo', fieldtype: 'HTML' },
			],
			primary_action_label: __('Enregistrer'),
			primary_action: () => {
				const note = (d.get_value('commentaire') || '').trim();
				if (!note) {
					frappe.msgprint(__('Veuillez saisir un commentaire.'));
					return;
				}
				const $dettes = d.fields_dict.dettes.$wrapper;
				// Dettes pas encore chargées : on n'invente pas « aucune dette », la trace part sans.
				const pieces = $dettes.find('.rp-tel-dette').length || $dettes.attr('data-pret') === '1'
					? $dettes.find('.rp-tel-dette:checked').map((i, el) => $(el).attr('data-piece')).get()
					: null;
				frappe.call({
					method: 'customization_app.api.enregistrer_relance_telephone',
					args: pieces === null ? { customer, commentaire: note } : { customer, commentaire: note, dettes: JSON.stringify(pieces) },
					freeze: true,
					freeze_message: __('Enregistrement…'),
					callback: () => {
						frappe.show_alert({
							message: __('Relance téléphonique enregistrée.'),
							indicator: 'green',
						});
						d.hide();
						// La dernière relance sous le nom, et le panneau du client s'il est déplié : à jour tout de
						// suite, sans recharger la liste (elle perdrait sa sélection et ses panneaux ouverts).
						if (client) {
							client.derniere_relance = {
								type: 'Téléphone', note, date: moment().format('DD/MM/YYYY HH:mm'),
								par: frappe.session.user_fullname || frappe.session.user,
								nb: ((client.derniere_relance || {}).nb || 0) + 1,
							};
						}
						delete this.histo[customer];
						this.render_table();
					},
				});
			},
		});
		d.show();
		const $z = d.fields_dict.dettes.$wrapper;
		const poser = (rows) => {
			const dettes = this.dettes_de(rows);
			const sel = this.debt_sel[customer];
			const total = dettes.reduce((s, x) => s + (x.restant_impaye ?? ((x.debit || 0) - (x.credit || 0))), 0);
			$z.attr('data-pret', '1').html(!dettes.length
				? `<div class="rp-tel-dettes"><i>${__('Aucune dette en cours pour ce client.')}</i></div>`
				: `<div class="rp-tel-dettes">
					<div class="t">${__('Cet appel concerne')} <span class="m">— ${__('décochez les dettes dont vous n\'avez pas parlé')}</span></div>
					${dettes.map((x) => {
						const refs = (x.references || []).filter((r) => r.reference_doctype !== 'Payment Entry')
							.map((r) => this.esc(r.reference_name)).join(', ');
						return `<label><input type="checkbox" class="rp-tel-dette" data-piece="${this.esc(x.voucher_no)}"
							${(sel ? sel.has(x.voucher_no) : !x.pas_livre) ? 'checked' : ''}>
							<span class="d">${this.esc(x.posting_date)}</span>
							<span class="p">${this.esc(refs || x.voucher_no)}${x.pas_livre ? ` <span class="rp-pas-livre">📦 ${__('Pas livré')}</span>` : ''}</span>
							<span class="l">${this.esc(x.account_label)}</span>
							<b>${this.fmt(x.restant_impaye ?? ((x.debit || 0) - (x.credit || 0)))}</b></label>`;
					}).join('')}
					<div class="tot">${__('Dette totale ce jour')} : <b>${this.fmt(total)}</b></div>
				</div>`);
		};
		if (this.details[customer]) poser(this.details[customer]);
		else {
			$z.html(`<div class="rp-tel-dettes"><i>${__('Chargement des dettes…')}</i></div>`);
			frappe.call({
				method: 'customization_app.api.get_relance_detail',
				args: { customer },
				callback: (r) => poser(r.message || []),
			});
		}
		// L'historique du client dans la fenêtre : ce qui a déjà été dit, et sur quelles dettes.
		const $h = d.fields_dict.histo.$wrapper;
		const montrer = () => $h.html(this.render_historique(this.histo[customer] || []));
		if (this.histo[customer] !== undefined) montrer();
		else frappe.call({
			method: 'customization_app.api.get_historique_relances',
			args: { customer },
			callback: (r) => { this.histo[customer] = r.message || []; montrer(); },
		});
	}

	/** ⚠️ MIS EN CACHE, PARCE QUE LE PANNEAU SE REDESSINE À CHAQUE CASE COCHÉE. Sans ce cache,
	 *  chaque clic sur une dette rappelait l'historique du client — une requête par clic, et le
	 *  bloc repassait par « Chargement… » sous les yeux de l'utilisateur. */
	load_historique(customer) {
		if (this.histo[customer] !== undefined) return;
		frappe.call({
			method: 'customization_app.api.get_historique_relances',
			args: { customer },
			callback: (r) => {
				this.histo[customer] = r.message || [];
				this.refresh_detail(customer);
			},
		});
	}

	render_historique(rows) {
		if (!rows.length) {
			return `<div class="rp-histo-empty">${__('Aucune relance enregistrée pour ce client.')}</div>`;
		}
		const icons = { 'Téléphone': '📞', SMS: '📱', Email: '✉️' };
		const items = rows
			.map((h) => {
				const icon = icons[h.type] || '🔔';
				return `<div class="rp-histo-item">
					<span class="rp-histo-type">${icon} ${this.esc(h.type)}</span>
					<span class="rp-histo-date">${this.esc(h.date)}</span>${h.par ? `<span class="rp-histo-par">· ${this.esc(h.par)}</span>` : ''}
					${h.note ? `<div class="rp-histo-note">${this.esc(h.note)}</div>` : ''}
					${(h.dettes || []).length ? `<div class="rp-histo-dettes">${__('Sur')} : ${h.dettes.map((x) =>
						`<span class="rp-histo-dette">${this.esc((x.refs || []).join(', ') || x.piece)} · ${this.fmt(x.montant)}</span>`).join(' ')}</div>` : ''}
					${h.total != null ? `<div class="rp-histo-dettes m">${__('Dette totale ce jour-là')} : ${this.fmt(h.total)}</div>` : ''}
				</div>`;
			})
			.join('');
		return `<div class="rp-histo-wrap">
			<div class="rp-histo-title">🗂 ${__('Historique des relances')}</div>
			${items}
		</div>`;
	}

	// ---------------------------------------------------------------
	//  Dialog relance (préparation + envoi)
	// ---------------------------------------------------------------
	/** Les dettes décochées doivent compter aussi dans une relance GROUPÉE.
	 *
	 *  ⚠️ ON NE DÉCLARE UNE SÉLECTION QUE POUR LES CLIENTS DONT LE PANNEAU A ÉTÉ OUVERT. Pour les
	 *  autres, `debt_sel` n'existe pas — envoyer une liste vide reviendrait à les exclure, alors
	 *  qu'ils n'ont simplement rien décoché. Absent veut dire « toutes ses dettes ».
	 */
	selections_courantes(customers) {
		const out = {};
		customers.forEach((cust) => {
			if (this.debt_sel[cust]) out[cust] = Array.from(this.debt_sel[cust]);
		});
		return Object.keys(out).length ? out : null;
	}

	/** `selections` : {client: [n° de pièce, …]} pour ne relancer que sur certaines dettes.
	 *  Absent = toutes les dettes du client, ce qui reste le geste courant. */
	open_relance_dialog(customers, selections) {
		if (!customers.length) {
			frappe.msgprint(__('Aucun client sélectionné.'));
			return;
		}
		frappe.call({
			method: 'customization_app.api.preparer_messages_relance',
			args: {
				customers: JSON.stringify(customers),
				selections: selections ? JSON.stringify(selections) : null,
			},
			freeze: true,
			freeze_message: __('Préparation des messages…'),
			callback: (r) => {
				const msgs = r.message || [];
				if (!msgs.length) {
					frappe.msgprint(__('Aucun message à préparer.'));
					return;
				}
				this.show_relance_dialog(msgs);
			},
		});
	}

	show_relance_dialog(msgs) {
		const d = new frappe.ui.Dialog({
			title: __('Préparer la relance ({0} client(s))', [msgs.length]),
			size: 'large',
			fields: [
				{
					fieldname: 'channel',
					label: __('Canal'),
					fieldtype: 'Select',
					options: [
						{ value: 'sms', label: __('SMS') },
						{ value: 'email', label: __('Email') },
						{ value: 'both', label: __('SMS + Email') },
					],
					default: 'both',
					reqd: 1,
				},
				{ fieldname: 'cards', fieldtype: 'HTML' },
			],
			primary_action_label: __('Envoyer'),
			primary_action: () => this.send_relance(d, msgs),
		});

		const $wrap = d.fields_dict.cards.$wrapper;
		const contactBadge = (m, channel) => {
			const sms = m.telephone
				? `📱 ${this.esc(m.telephone)}`
				: `<span style="color:#dc2626">📱 téléphone manquant</span>`;
			const email = m.email
				? `✉️ ${this.esc(m.email)}`
				: `<span style="color:#dc2626">✉️ email manquant</span>`;
			if (channel === 'sms') return sms;
			if (channel === 'email') return email;
			return `${sms} &nbsp; ${email}`;
		};
		const renderCards = () => {
			const channel = d.get_value('channel');
			const cards = msgs
				.map((m, i) => {
					const contact = contactBadge(m, channel);
					// Le montant affiché est celui des dettes RETENUES, pas l'ardoise entière :
					// le dire évite de croire à une erreur de calcul devant un total plus petit.
					const cible = (m.pieces || []).length
						? `<span class="rp-msg-cible">${__('{0} dette(s) ciblée(s)', [
								m.pieces.length,
						  ])}</span>`
						: '';
					return `
					<div class="rp-msg-card" data-i="${i}">
						<div class="hdr"><span>${this.esc(m.customer_name)} ${cible}</span><span>${this.tnd(m.total)}</span></div>
						<textarea rows="3" data-i="${i}">${this.esc(m.message)}</textarea>
						<div class="meta">${contact}</div>
					</div>`;
				})
				.join('');
			$wrap.html(cards);
		};

		renderCards();
		d.fields_dict.channel.$input.on('change', renderCards);
		d.show();
	}

	send_relance(d, msgs) {
		const channel = d.get_value('channel');
		// Récupère les messages éventuellement édités
		const payload = msgs.map((m, i) => {
			const $ta = d.fields_dict.cards.$wrapper.find(`textarea[data-i="${i}"]`);
			return {
				customer: m.customer,
				telephone: m.telephone,
				email: m.email,
				message: $ta.length ? $ta.val() : m.message,
				// sur quelles dettes porte ce message : gardé dans la trace de l'envoi
				dettes: m.dettes,
			};
		});

		const missing = payload.filter((p) => {
			if (channel === 'sms') return !p.telephone;
			if (channel === 'email') return !p.email;
			return !p.telephone && !p.email; // both : manquant seulement si aucun des deux
		});
		const proceed = () => {
			frappe.call({
				method: 'customization_app.api.envoyer_relance',
				args: { payload: JSON.stringify(payload), channel },
				freeze: true,
				freeze_message: __('Envoi en cours…'),
				callback: (r) => {
					const res = r.message || { sent: [], failed: [] };
					d.hide();
					frappe.msgprint({
						title: __('Résultat de la relance'),
						indicator: res.failed.length ? 'orange' : 'green',
						message:
							`<b>${res.sent.length}</b> ${__('envoyé(s)')}<br>` +
							(res.failed.length
								? `<b>${res.failed.length}</b> ${__('échec(s)')}:<br>` +
								  res.failed
										.map((f) => `• ${this.esc(f.customer)} — ${this.esc(f.reason)}`)
										.join('<br>')
								: ''),
					});
				},
			});
		};

		if (missing.length) {
			frappe.confirm(
				__('{0} client(s) sans coordonnée pour ce canal seront ignorés. Continuer ?', [
					missing.length,
				]),
				proceed
			);
		} else {
			proceed();
		}
	}

	// ---------------------------------------------------------------
	//  Export Excel (CSV compatible Excel)
	// ---------------------------------------------------------------
	export_excel() {
		if (!this.filtered.length) {
			frappe.msgprint(__('Rien à exporter.'));
			return;
		}
		const headers = [
			'Client',
			'Groupe',
			'Téléphone',
			'Email',
			'Dettes',
			'Chèques sans provision',
			'Traites sans provision',
			'Total',
			'À relancer (livré)',
			'Pas livré',
			'Relancé par',
		];
		const data = this.filtered.map((c) => [
			c.customer_name,
			c.customer_group,
			c.telephone,
			c.email,
			c.dettes,
			c.cheques,
			c.traites,
			c.total,
			c.relancable ?? c.total,
			c.pas_livre || 0,
			(c.parts || []).map((p) => `${p.nom || 'Personne'} ${this.fmt(p.montant)}`).join(' ; ') || c.responsable_nom || '',
		]);
		frappe.tools.downloadify([headers, ...data], null, 'Relance_Paiements');
	}
}
