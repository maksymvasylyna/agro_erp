def register_blueprints(app):
    from admin_auth import admin_bp
    app.register_blueprint(admin_bp)
    from modules.reference.routes import bp as reference_bp
    from modules.reference.units.routes import bp as units_bp
    from modules.reference.categories.routes import bp as categories_bp
    from modules.reference.currencies.routes import bp as currencies_bp
    from modules.reference.manufacturers.routes import bp as manufacturers_bp
    from modules.reference.payers.routes import bp as payers_bp
    from modules.reference.clusters.routes import bp as clusters_bp
    from modules.reference.cultures.routes import bp as cultures_bp
    from modules.reference.groups.routes import bp as groups_bp
    from modules.reference.companies.routes import companies_bp
    from modules.reference.products.routes import products_bp
    from modules.reference.seeds.routes import seeds_bp
    from modules.reference.nutrition.routes import fertilizers_bp, biostimulants_bp
    from modules.materials.routes import materials_bp
    from modules.reference.fields.routes import fields_bp
    from modules.structure.routes import structure_bp
    from modules.structure.fields_structure.routes import fields_structure_bp
    from modules.structure.rotation.routes import rotation_bp
    from modules.structure.summary_structure.routes import bp as summary_structure_bp
    from modules.plans.routes import plans_bp
    from modules.plans.new_plans.routes import new_plans_bp
    from modules.plans.ready_plans.routes import ready_plans_bp
    from modules.plans.approved_plans import bp as approved_plans_bp
    from modules.reference.treatment_types.routes import treatment_types_bp
    from modules.purchases.routes import purchases_bp
    from modules.purchases.needs.routes import needs_bp
    from modules.purchases.payer_allocation.routes import bp as payer_allocation_bp
    from modules.purchases.payments.routes import payments_bp  # ✅ додано
    from modules.requests import requests_bp
    
    #Склад
    from modules.warehouse import warehouse_bp
    from modules.reference.warehouses.routes import warehouses_bp
    from modules.warehouse.requests import warehouse_requests_bp

    from modules.requests.shipments import shipments_requests_bp

    from modules.plans.summary import summary_bp
    

    app.register_blueprint(reference_bp)
    app.register_blueprint(units_bp)
    app.register_blueprint(categories_bp)
    app.register_blueprint(currencies_bp)
    app.register_blueprint(manufacturers_bp)
    app.register_blueprint(payers_bp)
    app.register_blueprint(clusters_bp)
    app.register_blueprint(cultures_bp)
    app.register_blueprint(groups_bp)
    app.register_blueprint(companies_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(seeds_bp)
    app.register_blueprint(fertilizers_bp)
    app.register_blueprint(biostimulants_bp)
    app.register_blueprint(materials_bp)
    app.register_blueprint(fields_bp)
    app.register_blueprint(structure_bp)
    app.register_blueprint(fields_structure_bp)
    app.register_blueprint(rotation_bp)
    app.register_blueprint(summary_structure_bp)
    app.register_blueprint(plans_bp, url_prefix='/plans')
    app.register_blueprint(new_plans_bp)
    app.register_blueprint(ready_plans_bp)
    app.register_blueprint(treatment_types_bp)
    app.register_blueprint(approved_plans_bp, url_prefix='/approved_plans')

    # Блок "Закупівля"
    app.register_blueprint(purchases_bp)
    app.register_blueprint(needs_bp)
    app.register_blueprint(payer_allocation_bp)
    app.register_blueprint(payments_bp)  # ✅ додано

    # Блок "Заявки"
    app.register_blueprint(requests_bp, url_prefix='/requests')
    app.register_blueprint(shipments_requests_bp)
    # Блок "Склад"
    app.register_blueprint(warehouse_bp)
    app.register_blueprint(warehouses_bp)
    app.register_blueprint(warehouse_requests_bp)

    app.register_blueprint(summary_bp)


    # Main production planning is now exclusively the new builder. Keep
    # registered legacy blueprints for compatibility of imports/url_for,
    # but intercept their HTTP routes before any old action can run.
    # The isolated legacy test factory stays available for rollback checks.
    from flask import abort, redirect, request, url_for

    @app.before_request
    def retire_legacy_planning():
        if not app.config.get("AGROERP_V2_PRODUCTION_ENABLED"):
            return None
        destinations = {
            "new_plans": "v2_builder.index",
            "ready_plans": "v2_builder.ready_list",
            "approved_plans": "v2_builder.approved_list",
            "summary": "v2_builder.summary",
        }
        target = destinations.get(request.blueprint)
        if target is None:
            return None
        if request.method in ("GET", "HEAD"):
            # Old detail IDs/PDF routes are not reused for new plans.
            # Redirect to the corresponding list instead.
            filters = {}
            if request.blueprint == "summary":
                for key in ("company_id", "culture_id"):
                    value = request.args.get(key, type=int)
                    if value is not None and value > 0:
                        filters[key] = value
            return redirect(url_for(target, **filters), code=302)
        abort(410, description="Попередню версію планування вимкнено. Відкрийте розділ «Плани».")
