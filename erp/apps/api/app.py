"""FastAPI application factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from erp.apps.api.analytics_composition import compose_analytics
from erp.apps.api.esocial_composition import compose_esocial
from erp.apps.api.finance_workflow import M22PayableApprovalGateway
from erp.apps.api.fiscal_receiving import PostgresFiscalReceivingReconciliation
from erp.apps.api.import_composition import compose_imports
from erp.apps.api.ingress import CentralApi
from erp.apps.api.middleware import CorrelationIdMiddleware, RequestIdMiddleware
from erp.apps.api.payroll_composition import compose_payroll
from erp.apps.api.procurement_matching import PostgresMatchingOperations
from erp.apps.api.procurement_matching_governance import (
    MatchingWorkflowAuthorization,
    PostgresMatchingGovernanceOperations,
)
from erp.apps.api.procurement_receipts import PostgresGoodsReceiptOperations
from erp.apps.api.production_cockpit import router as production_router
from erp.apps.api.routes import health_router
from erp.apps.api.sales_cockpit_costs import PostgresSalesCockpitCostProvider
from erp.apps.api.sales_workflow import WorkflowDiscountGateway
from erp.apps.api.server_composition import compose_server_readiness
from erp.apps.api.settings_composition import compose_settings
from erp.apps.api.treasury_candidates import PostgresTreasuryPaymentCandidateProvider
from erp.apps.api.treasury_execution import M22PaymentBatchApprovalGateway
from erp.apps.web.mount import mount_web
from erp.modules.admin.api import router as admin_router
from erp.modules.admin.api.session_context import router as session_router
from erp.modules.admin.application import (
    CorporateCreationService,
    CorporateHierarchyService,
    ListCompaniesService,
    SecurityContextResolver,
)
from erp.modules.admin.contracts import CompanyAccessService
from erp.modules.admin.infrastructure import (
    PostgresCorporateCommandStore,
    PostgresCorporateDirectory,
)
from erp.modules.admin.infrastructure.dev_security import DevSecurityContextResolver
from erp.modules.analytics.api.boundary import AnalyticsNoStoreMiddleware
from erp.modules.analytics.api.routes import router as analytics_router
from erp.modules.analytics.application.queries import AnalyticsQueryService
from erp.modules.analytics.infrastructure.database import AnalyticsDatabase
from erp.modules.customer.api import router as customer_router
from erp.modules.customer.application import (
    Customer360Service,
    CustomerDuplicateService,
    CustomerGroupService,
    CustomerQueries,
    CustomerUpdateService,
)
from erp.modules.customer.application.creation import CustomerCreationService
from erp.modules.customer.application.permissions import CustomerAuthorization
from erp.modules.customer.infrastructure.customer360 import PostgresCustomer360
from erp.modules.customer.infrastructure.customer_creation import PostgresCustomerCreation
from erp.modules.customer.infrastructure.customer_directory import PostgresCustomerDirectory
from erp.modules.customer.infrastructure.customer_duplicates import PostgresCustomerDuplicates
from erp.modules.customer.infrastructure.customer_groups import PostgresCustomerGroups
from erp.modules.customer.infrastructure.customer_updates import PostgresCustomerUpdates
from erp.modules.finance.api import router as finance_router
from erp.modules.finance.application import (
    BankReconciliationApplicationService,
    CashFlowApplicationService,
    FinanceAuthorization,
    FinanceCockpitService,
    PayableApplicationService,
    TreasuryApplicationService,
    TreasuryQueryService,
)
from erp.modules.finance.infrastructure import (
    PostgresBankReconciliationStore,
    PostgresCashFlowStore,
    PostgresFinanceCockpitReader,
    PostgresPayableStore,
    PostgresTreasuryStore,
)
from erp.modules.fiscal.api import router as fiscal_router
from erp.modules.fiscal.application import (
    FiscalArtifactStoragePort,
    FiscalAuthorization,
    FiscalCockpitService,
    FiscalDocumentService,
    FiscalDocumentStorageService,
    FiscalIssuanceWorker,
    FiscalOperationsService,
    FiscalReceivingReconciliationService,
    InboundFiscalDocumentService,
)
from erp.modules.fiscal.infrastructure import (
    PostgresFiscalCockpitReader,
    PostgresFiscalDocumentStore,
    PostgresFiscalIssuanceStore,
    PostgresInboundFiscalOperations,
    SefazMockAdapter,
)
from erp.modules.governance.api import router as import_router
from erp.modules.governance.application.imports import ImportService
from erp.modules.hr.api.boundary import HrNoStoreMiddleware
from erp.modules.hr.api.routes import router as hr_router
from erp.modules.hr.application.ingestion import HrIngestionService
from erp.modules.hr.application.permissions import HrAuthorization
from erp.modules.hr.application.queries import HrQueryService
from erp.modules.hr.application.service import HrApplicationService
from erp.modules.hr.infrastructure.queries import PostgresHrReader
from erp.modules.hr.infrastructure.rep_gateway import RegisteredRepGateway
from erp.modules.hr.infrastructure.unit_of_work import PostgresHrUnitOfWork
from erp.modules.inventory.api import router as inventory_router
from erp.modules.inventory.application import (
    InventoryAdjustmentService,
    InventoryAuthorization,
    InventoryAvailabilityQueryService,
    InventoryCatalogService,
    InventoryQueries,
    InventoryReservationQueryService,
    InventoryReservationService,
)
from erp.modules.inventory.infrastructure import PostgresInventoryCatalogue
from erp.modules.inventory.infrastructure.adjustments import PostgresInventoryAdjustments
from erp.modules.inventory.infrastructure.reservations import PostgresInventoryReservations
from erp.modules.master_data.api.boundary import MdmNoStoreMiddleware
from erp.modules.master_data.api.routes import router as mdm_router
from erp.modules.master_data.application.banking import BankingService
from erp.modules.master_data.application.partners import BusinessPartnerService
from erp.modules.master_data.application.permissions import MdmAuthorization
from erp.modules.master_data.infrastructure.unit_of_work import PostgresMdmUnitOfWork
from erp.modules.payroll.api.boundary import PayrollNoStoreMiddleware
from erp.modules.payroll.api.esocial_routes import router as esocial_router
from erp.modules.payroll.api.routes import router as payroll_router
from erp.modules.pricing.api import router as pricing_router
from erp.modules.pricing.application import (
    PricingAuthorization,
    PricingCatalogService,
    PricingResolutionService,
    PricingSimulationService,
    PricingSnapshotQueryService,
)
from erp.modules.pricing.infrastructure import (
    PostgresPricingCatalogue,
    PostgresPricingResolver,
    PostgresPricingSnapshots,
)
from erp.modules.procurement.api import router as procurement_router
from erp.modules.procurement.application import (
    GoodsReceiptService,
    MatchingCommandService,
    MatchingGovernanceService,
    MatchingQueryService,
    ProcurementAuthorization,
    ProcurementCockpitService,
    PurchasingService,
    SupplierService,
)
from erp.modules.procurement.infrastructure import (
    PostgresProcurementCockpitReader,
    PostgresPurchasingStore,
    PostgresSupplierStore,
)
from erp.modules.product.api import router as product_router
from erp.modules.product.application import ProductQueries
from erp.modules.product.application.barcodes import ProductBarcodeService
from erp.modules.product.application.creation import ProductCreationService
from erp.modules.product.application.lifecycle import ProductLifecycleService
from erp.modules.product.application.permissions import ProductAuthorization
from erp.modules.product.application.updates import ProductUpdateService
from erp.modules.product.infrastructure.product_barcodes import PostgresProductBarcodes
from erp.modules.product.infrastructure.product_creation import PostgresProductCreation
from erp.modules.product.infrastructure.product_directory import PostgresProductDirectory
from erp.modules.product.infrastructure.product_lifecycle import PostgresProductLifecycle
from erp.modules.product.infrastructure.product_updates import PostgresProductUpdates
from erp.modules.production.application import (
    ProductionAuthorization,
    ProductionCockpitService,
)
from erp.modules.production.infrastructure import PostgresProductionCockpitReader
from erp.modules.sales.api import router as sales_router
from erp.modules.sales.application import (
    DiscountApprovalService,
    SalesAuthorization,
    SalesCockpitService,
    SalesOrderCancellationService,
    SalesOrderConversionService,
    SalesOrderReservationService,
    SalesOrderService,
    SalesQuoteLifecycleService,
    SalesQuoteService,
)
from erp.modules.sales.infrastructure import (
    PostgresDiscountApproval,
    PostgresSalesCockpitReader,
    PostgresSalesOrderCancellation,
    PostgresSalesOrderConversion,
    PostgresSalesOrderReservations,
    PostgresSalesOrders,
    PostgresSalesQuoteLifecycle,
    PostgresSalesQuotes,
)
from erp.modules.system_settings.api.boundary import SettingsNoStoreMiddleware
from erp.modules.system_settings.api.routes import router as settings_router
from erp.modules.system_settings.application.diagnostics import SettingsDiagnosticsService
from erp.modules.wms.api import router as wms_router
from erp.modules.wms.application import (
    PackingService,
    PickingTaskScanService,
    PickingWaveService,
    WmsAuthorization,
    WmsCockpitService,
)
from erp.modules.wms.infrastructure import (
    PostgresPackingStore,
    PostgresPickingTaskStore,
    PostgresPickingWaveStore,
    PostgresWmsCockpitReader,
)
from erp.modules.workflow.api import router as workflow_router
from erp.modules.workflow.application import (
    WorkflowApprovalQueryService,
    WorkflowAuthorization,
    WorkflowDecisionService,
    WorkflowDefinitionService,
    WorkflowInstanceService,
)
from erp.modules.workflow.infrastructure import (
    PostgresWorkflowApprovals,
    PostgresWorkflowDecisions,
    PostgresWorkflowDefinitions,
    PostgresWorkflowInstances,
)
from erp.platform.config import Environment, Settings, get_settings
from erp.platform.config.deployment import server_profile
from erp.platform.database import Database, ManagedDatabase
from erp.platform.deployment.readiness import ServerReadiness
from erp.platform.errors import register_error_handlers
from erp.platform.observability import configure_logging
from erp.platform.storage.minio import MinioStorage

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    database: ManagedDatabase | None = None,
    *,
    company_query_service: ListCompaniesService | None = None,
    corporate_creation_service: CorporateCreationService | None = None,
    corporate_hierarchy_service: CorporateHierarchyService | None = None,
    security_context_resolver: SecurityContextResolver | None = None,
    product_queries: ProductQueries | None = None,
    product_creation: ProductCreationService | None = None,
    product_updates: ProductUpdateService | None = None,
    product_lifecycle: ProductLifecycleService | None = None,
    product_barcodes: ProductBarcodeService | None = None,
    imports: ImportService | None = None,
    customer_queries: CustomerQueries | None = None,
    customer_creation: CustomerCreationService | None = None,
    customer_updates: CustomerUpdateService | None = None,
    customer_groups: CustomerGroupService | None = None,
    customer_duplicates: CustomerDuplicateService | None = None,
    customer_360: Customer360Service | None = None,
    procurement_suppliers: SupplierService | None = None,
    procurement_purchasing: PurchasingService | None = None,
    procurement_goods_receipts: GoodsReceiptService | None = None,
    procurement_matching_commands: MatchingCommandService | None = None,
    procurement_matching_queries: MatchingQueryService | None = None,
    procurement_matching_governance: MatchingGovernanceService | None = None,
    procurement_cockpit: ProcurementCockpitService | None = None,
    fiscal_documents: FiscalDocumentService | None = None,
    fiscal_operations: FiscalOperationsService | None = None,
    fiscal_receiving_reconciliation: FiscalReceivingReconciliationService | None = None,
    inbound_fiscal_documents: InboundFiscalDocumentService | None = None,
    fiscal_artifact_storage: FiscalArtifactStoragePort | None = None,
    fiscal_cockpit: FiscalCockpitService | None = None,
    finance_payables: PayableApplicationService | None = None,
    finance_treasury: TreasuryApplicationService | None = None,
    finance_treasury_queries: TreasuryQueryService | None = None,
    finance_reconciliation: BankReconciliationApplicationService | None = None,
    finance_cash_flow: CashFlowApplicationService | None = None,
    finance_cockpit: FinanceCockpitService | None = None,
    inventory_queries: InventoryQueries | None = None,
    inventory_creation: InventoryCatalogService | None = None,
    inventory_adjustments: InventoryAdjustmentService | None = None,
    inventory_availability: InventoryAvailabilityQueryService | None = None,
    inventory_reservation_queries: InventoryReservationQueryService | None = None,
    inventory_reservations: InventoryReservationService | None = None,
    pricing_catalogue: PricingCatalogService | None = None,
    pricing_resolution: PricingResolutionService | None = None,
    pricing_simulation: PricingSimulationService | None = None,
    pricing_snapshots: PricingSnapshotQueryService | None = None,
    production_cockpit: ProductionCockpitService | None = None,
    sales_channel_cockpit: SalesCockpitService | None = None,
    wms_operations_cockpit: WmsCockpitService | None = None,
    wms_picking_waves: PickingWaveService | None = None,
    wms_picking_tasks: PickingTaskScanService | None = None,
    wms_packing: PackingService | None = None,
    workflow_definitions: WorkflowDefinitionService | None = None,
    workflow_instances: WorkflowInstanceService | None = None,
    workflow_approvals: WorkflowApprovalQueryService | None = None,
    workflow_decisions: WorkflowDecisionService | None = None,
    sales_quotes: SalesQuoteService | None = None,
    sales_quote_lifecycle: SalesQuoteLifecycleService | None = None,
    sales_discount_approvals: DiscountApprovalService | None = None,
    sales_order_conversion: SalesOrderConversionService | None = None,
    sales_orders: SalesOrderService | None = None,
    sales_order_reservations: SalesOrderReservationService | None = None,
    sales_order_cancellation: SalesOrderCancellationService | None = None,
    hr_commands: HrApplicationService | None = None,
    hr_queries: HrQueryService | None = None,
    hr_ingestion: HrIngestionService | None = None,
    mdm_partners: BusinessPartnerService | None = None,
    mdm_banking: BankingService | None = None,
    server_readiness: ServerReadiness | None = None,
    analytics_queries: AnalyticsQueryService | None = None,
    analytics_database: AnalyticsDatabase | None = None,
) -> FastAPI:
    """Build the public HTTP application."""
    resolved_settings = Settings.model_validate((settings or get_settings()).model_dump())
    if (
        isinstance(security_context_resolver, DevSecurityContextResolver)
        and not resolved_settings.dev_auth_enabled
    ):
        raise ValueError("Development identity requires the application flag to be enabled.")
    if resolved_settings.dev_auth_enabled:
        # Revalidate even Settings.model_copy(update=...) cannot enable this in production.
        resolved_settings = Settings.model_validate(resolved_settings.model_dump())
        if security_context_resolver is None:
            security_context_resolver = DevSecurityContextResolver(resolved_settings)
    resolved_database = database or Database(resolved_settings)
    if imports is None and isinstance(resolved_database, Database):
        imports = compose_imports(resolved_database, resolved_settings)
    resolved_company_query_service = company_query_service
    resolved_corporate_creation_service = corporate_creation_service
    resolved_corporate_hierarchy_service = corporate_hierarchy_service
    resolved_product_queries = product_queries
    resolved_customer_queries = customer_queries
    resolved_customer_creation = customer_creation
    resolved_customer_updates = customer_updates
    resolved_customer_groups = customer_groups
    resolved_customer_duplicates = customer_duplicates
    resolved_customer_360 = customer_360
    resolved_procurement_suppliers = procurement_suppliers
    resolved_procurement_purchasing = procurement_purchasing
    resolved_procurement_goods_receipts = procurement_goods_receipts
    resolved_procurement_matching_commands = procurement_matching_commands
    resolved_procurement_matching_queries = procurement_matching_queries
    resolved_procurement_matching_governance = procurement_matching_governance
    resolved_procurement_cockpit = procurement_cockpit
    resolved_fiscal_documents = fiscal_documents
    resolved_fiscal_operations = fiscal_operations
    resolved_fiscal_receiving_reconciliation = fiscal_receiving_reconciliation
    resolved_inbound_fiscal_documents = inbound_fiscal_documents
    resolved_fiscal_document_storage: FiscalDocumentStorageService | None = None
    resolved_fiscal_cockpit = fiscal_cockpit
    resolved_finance_payables = finance_payables
    resolved_finance_treasury = finance_treasury
    resolved_finance_treasury_queries = finance_treasury_queries
    resolved_finance_reconciliation = finance_reconciliation
    resolved_finance_cash_flow = finance_cash_flow
    resolved_finance_cockpit = finance_cockpit
    resolved_inventory_queries = inventory_queries
    resolved_inventory_creation = inventory_creation
    resolved_inventory_adjustments = inventory_adjustments
    resolved_inventory_availability = inventory_availability
    resolved_inventory_reservation_queries = inventory_reservation_queries
    resolved_inventory_reservations = inventory_reservations
    resolved_pricing_catalogue = pricing_catalogue
    resolved_pricing_resolution = pricing_resolution
    resolved_pricing_simulation = pricing_simulation
    resolved_pricing_snapshots = pricing_snapshots
    resolved_production_cockpit = production_cockpit
    resolved_sales_channel_cockpit = sales_channel_cockpit
    resolved_wms_operations_cockpit = wms_operations_cockpit
    resolved_wms_picking_waves = wms_picking_waves
    resolved_wms_picking_tasks = wms_picking_tasks
    resolved_wms_packing = wms_packing
    resolved_workflow_definitions = workflow_definitions
    resolved_workflow_instances = workflow_instances
    resolved_workflow_approvals = workflow_approvals
    resolved_workflow_decisions = workflow_decisions
    resolved_sales_quotes = sales_quotes
    resolved_sales_quote_lifecycle = sales_quote_lifecycle
    resolved_sales_discount_approvals = sales_discount_approvals
    resolved_sales_order_conversion = sales_order_conversion
    resolved_sales_orders = sales_orders
    resolved_sales_order_reservations = sales_order_reservations
    resolved_sales_order_cancellation = sales_order_cancellation
    sales_authorization = (
        SalesAuthorization(CompanyAccessService(PostgresCorporateDirectory(resolved_database)))
        if isinstance(resolved_database, Database)
        else None
    )
    if resolved_sales_quotes is None and isinstance(resolved_database, Database):
        assert sales_authorization is not None
        resolved_sales_quotes = SalesQuoteService(
            PostgresSalesQuotes(resolved_database),
            sales_authorization,
        )
    if resolved_sales_quote_lifecycle is None and isinstance(resolved_database, Database):
        assert sales_authorization is not None
        resolved_sales_quote_lifecycle = SalesQuoteLifecycleService(
            PostgresSalesQuoteLifecycle(resolved_database), sales_authorization
        )
    if resolved_sales_order_conversion is None and isinstance(resolved_database, Database):
        assert sales_authorization is not None
        resolved_sales_order_conversion = SalesOrderConversionService(
            PostgresSalesOrderConversion(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            sales_authorization,
        )
    if resolved_sales_orders is None and isinstance(resolved_database, Database):
        assert sales_authorization is not None
        resolved_sales_orders = SalesOrderService(
            PostgresSalesOrders(resolved_database), sales_authorization
        )
    if resolved_sales_order_reservations is None and isinstance(resolved_database, Database):
        assert sales_authorization is not None
        resolved_sales_order_reservations = SalesOrderReservationService(
            PostgresSalesOrderReservations(
                resolved_database,
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            ),
            sales_authorization,
        )
    if resolved_sales_order_cancellation is None and isinstance(resolved_database, Database):
        assert sales_authorization is not None
        resolved_sales_order_cancellation = SalesOrderCancellationService(
            PostgresSalesOrderCancellation(
                resolved_database,
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            ),
            sales_authorization,
        )
    if isinstance(resolved_database, Database) and (
        resolved_inventory_queries is None
        or resolved_inventory_creation is None
        or resolved_inventory_adjustments is None
        or resolved_inventory_availability is None
        or resolved_inventory_reservation_queries is None
        or resolved_inventory_reservations is None
    ):
        inventory_catalogue = PostgresInventoryCatalogue(resolved_database)
        inventory_reservation_store = PostgresInventoryReservations(
            resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
        )
        inventory_authorization = InventoryAuthorization(
            CompanyAccessService(PostgresCorporateDirectory(resolved_database))
        )
        if resolved_inventory_queries is None:
            resolved_inventory_queries = InventoryQueries(
                inventory_catalogue, inventory_authorization
            )
        if resolved_inventory_creation is None:
            resolved_inventory_creation = InventoryCatalogService(
                inventory_catalogue, inventory_authorization
            )
        if resolved_inventory_adjustments is None:
            resolved_inventory_adjustments = InventoryAdjustmentService(
                PostgresInventoryAdjustments(
                    resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
                ),
                inventory_authorization,
            )
        if resolved_inventory_availability is None:
            resolved_inventory_availability = InventoryAvailabilityQueryService(
                inventory_reservation_store, inventory_authorization
            )
        if resolved_inventory_reservation_queries is None:
            resolved_inventory_reservation_queries = InventoryReservationQueryService(
                inventory_reservation_store, inventory_authorization
            )
        if resolved_inventory_reservations is None:
            resolved_inventory_reservations = InventoryReservationService(
                inventory_reservation_store, inventory_authorization
            )
    if resolved_pricing_catalogue is None and isinstance(resolved_database, Database):
        resolved_pricing_catalogue = PricingCatalogService(
            PostgresPricingCatalogue(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            PricingAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_pricing_resolution is None and isinstance(resolved_database, Database):
        resolved_pricing_resolution = PricingResolutionService(
            PostgresPricingResolver(resolved_database),
            PricingAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_pricing_simulation is None and isinstance(resolved_database, Database):
        resolved_pricing_simulation = PricingSimulationService(
            PostgresPricingResolver(resolved_database),
            PricingAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_pricing_snapshots is None and isinstance(resolved_database, Database):
        resolved_pricing_snapshots = PricingSnapshotQueryService(
            PostgresPricingSnapshots(resolved_database),
            PricingAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_production_cockpit is None and isinstance(resolved_database, Database):
        resolved_production_cockpit = ProductionCockpitService(
            PostgresProductionCockpitReader(resolved_database),
            ProductionAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_sales_channel_cockpit is None and isinstance(resolved_database, Database):
        resolved_sales_channel_cockpit = SalesCockpitService(
            PostgresSalesCockpitReader(
                resolved_database,
                PostgresSalesCockpitCostProvider(resolved_database),
            ),
            SalesAuthorization(CompanyAccessService(PostgresCorporateDirectory(resolved_database))),
        )
    if resolved_wms_operations_cockpit is None and isinstance(resolved_database, Database):
        resolved_wms_operations_cockpit = WmsCockpitService(
            PostgresWmsCockpitReader(resolved_database),
            WmsAuthorization(CompanyAccessService(PostgresCorporateDirectory(resolved_database))),
        )
    if resolved_wms_picking_waves is None and isinstance(resolved_database, Database):
        resolved_wms_picking_waves = PickingWaveService(
            PostgresPickingWaveStore(resolved_database),
            WmsAuthorization(CompanyAccessService(PostgresCorporateDirectory(resolved_database))),
        )
    if resolved_wms_picking_tasks is None and isinstance(resolved_database, Database):
        resolved_wms_picking_tasks = PickingTaskScanService(
            PostgresPickingTaskStore(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            WmsAuthorization(CompanyAccessService(PostgresCorporateDirectory(resolved_database))),
        )
    if resolved_wms_packing is None and isinstance(resolved_database, Database):
        resolved_wms_packing = PackingService(
            PostgresPackingStore(resolved_database),
            WmsAuthorization(CompanyAccessService(PostgresCorporateDirectory(resolved_database))),
        )
    if resolved_workflow_definitions is None and isinstance(resolved_database, Database):
        resolved_workflow_definitions = WorkflowDefinitionService(
            PostgresWorkflowDefinitions(resolved_database),
            WorkflowAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_workflow_instances is None and isinstance(resolved_database, Database):
        resolved_workflow_instances = WorkflowInstanceService(
            PostgresWorkflowInstances(resolved_database),
            WorkflowAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_sales_discount_approvals is None and isinstance(resolved_database, Database):
        assert sales_authorization is not None
        assert resolved_workflow_instances is not None
        resolved_sales_discount_approvals = DiscountApprovalService(
            PostgresSalesQuotes(resolved_database),
            PostgresDiscountApproval(resolved_database),
            WorkflowDiscountGateway(resolved_workflow_instances),
            sales_authorization,
        )
    if resolved_workflow_approvals is None and isinstance(resolved_database, Database):
        resolved_workflow_approvals = WorkflowApprovalQueryService(
            PostgresWorkflowApprovals(resolved_database),
            WorkflowAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_workflow_decisions is None and isinstance(resolved_database, Database):
        resolved_workflow_decisions = WorkflowDecisionService(
            PostgresWorkflowDecisions(resolved_database),
            WorkflowAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_customer_360 is None and isinstance(resolved_database, Database):
        resolved_customer_360 = Customer360Service(
            PostgresCustomer360(resolved_database),
            CustomerAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_customer_duplicates is None and isinstance(resolved_database, Database):
        resolved_customer_duplicates = CustomerDuplicateService(
            PostgresCustomerDuplicates(resolved_database),
            CustomerAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_customer_groups is None and isinstance(resolved_database, Database):
        resolved_customer_groups = CustomerGroupService(
            PostgresCustomerGroups(resolved_database),
            CustomerAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_customer_updates is None and isinstance(resolved_database, Database):
        resolved_customer_updates = CustomerUpdateService(
            PostgresCustomerUpdates(resolved_database),
            CustomerAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_customer_creation is None and isinstance(resolved_database, Database):
        resolved_customer_creation = CustomerCreationService(
            PostgresCustomerCreation(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            CustomerAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_customer_queries is None and isinstance(resolved_database, Database):
        resolved_customer_queries = CustomerQueries(
            PostgresCustomerDirectory(resolved_database),
            CustomerAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_procurement_suppliers is None and isinstance(resolved_database, Database):
        resolved_procurement_suppliers = SupplierService(
            PostgresSupplierStore(resolved_database),
            ProcurementAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_procurement_purchasing is None and isinstance(resolved_database, Database):
        resolved_procurement_purchasing = PurchasingService(
            PostgresPurchasingStore(resolved_database),
            ProcurementAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_procurement_goods_receipts is None and isinstance(resolved_database, Database):
        resolved_procurement_goods_receipts = GoodsReceiptService(
            PostgresGoodsReceiptOperations(
                resolved_database,
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
                require_fiscal_reconciliation=True,
            ),
            ProcurementAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if isinstance(resolved_database, Database) and (
        resolved_procurement_matching_commands is None
        or resolved_procurement_matching_queries is None
    ):
        matching_operations = PostgresMatchingOperations(
            resolved_database,
            ttl_seconds=resolved_settings.idempotency_ttl_seconds,
        )
        matching_authorization = ProcurementAuthorization(
            CompanyAccessService(PostgresCorporateDirectory(resolved_database))
        )
        if resolved_procurement_matching_commands is None:
            resolved_procurement_matching_commands = MatchingCommandService(
                matching_operations,
                matching_authorization,
            )
        if resolved_procurement_matching_queries is None:
            resolved_procurement_matching_queries = MatchingQueryService(
                matching_operations,
                matching_authorization,
            )
    if resolved_procurement_matching_governance is None and isinstance(resolved_database, Database):
        companies = CompanyAccessService(PostgresCorporateDirectory(resolved_database))
        resolved_procurement_matching_governance = MatchingGovernanceService(
            PostgresMatchingGovernanceOperations(
                resolved_database,
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            ),
            MatchingWorkflowAuthorization(
                ProcurementAuthorization(companies),
                WorkflowAuthorization(companies),
            ),
        )
    if resolved_procurement_cockpit is None and isinstance(resolved_database, Database):
        resolved_procurement_cockpit = ProcurementCockpitService(
            PostgresProcurementCockpitReader(resolved_database),
            ProcurementAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_fiscal_documents is None and isinstance(resolved_database, Database):
        resolved_fiscal_documents = FiscalDocumentService(
            PostgresFiscalDocumentStore(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            FiscalAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_fiscal_cockpit is None and isinstance(resolved_database, Database):
        resolved_fiscal_cockpit = FiscalCockpitService(
            PostgresFiscalCockpitReader(resolved_database),
            FiscalAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if (
        resolved_fiscal_operations is None
        and isinstance(resolved_database, Database)
        and resolved_settings.dev_auth_enabled
        and resolved_settings.environment in {Environment.LOCAL, Environment.TEST}
    ):
        authorization = FiscalAuthorization(
            CompanyAccessService(PostgresCorporateDirectory(resolved_database))
        )
        resolved_fiscal_operations = FiscalOperationsService(
            FiscalIssuanceWorker(
                PostgresFiscalIssuanceStore(resolved_database), SefazMockAdapter()
            ),
            authorization,
        )
    if (
        resolved_inbound_fiscal_documents is None
        and isinstance(resolved_database, Database)
        and resolved_settings.dev_auth_enabled
        and resolved_settings.environment in {Environment.LOCAL, Environment.TEST}
    ):
        resolved_inbound_fiscal_documents = InboundFiscalDocumentService(
            PostgresInboundFiscalOperations(
                resolved_database,
                SefazMockAdapter(),
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            ),
            FiscalAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_fiscal_receiving_reconciliation is None and isinstance(resolved_database, Database):
        resolved_fiscal_receiving_reconciliation = FiscalReceivingReconciliationService(
            PostgresFiscalReceivingReconciliation(
                resolved_database,
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            ),
            FiscalAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_finance_payables is None and isinstance(resolved_database, Database):
        resolved_finance_payables = PayableApplicationService(
            PostgresPayableStore(
                resolved_database,
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
                approval_gateway=M22PayableApprovalGateway(),
            ),
            FinanceAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if (
        resolved_finance_treasury is None or resolved_finance_treasury_queries is None
    ) and isinstance(resolved_database, Database):
        treasury_authorization = FinanceAuthorization(
            CompanyAccessService(PostgresCorporateDirectory(resolved_database))
        )
        treasury_store = PostgresTreasuryStore(
            resolved_database,
            ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            approval_gateway_factory=M22PaymentBatchApprovalGateway,
            candidate_provider_factory=PostgresTreasuryPaymentCandidateProvider,
        )
        if resolved_finance_treasury is None:
            resolved_finance_treasury = TreasuryApplicationService(
                treasury_store,
                treasury_authorization,
            )
        if resolved_finance_treasury_queries is None:
            resolved_finance_treasury_queries = TreasuryQueryService(
                treasury_store,
                treasury_authorization,
            )
    if resolved_finance_reconciliation is None and isinstance(resolved_database, Database):
        resolved_finance_reconciliation = BankReconciliationApplicationService(
            PostgresBankReconciliationStore(resolved_database),
            FinanceAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_finance_cash_flow is None and isinstance(resolved_database, Database):
        resolved_finance_cash_flow = CashFlowApplicationService(
            PostgresCashFlowStore(
                resolved_database,
                ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            ),
            FinanceAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_finance_cockpit is None and isinstance(resolved_database, Database):
        resolved_finance_cockpit = FinanceCockpitService(
            PostgresFinanceCockpitReader(resolved_database),
            FinanceAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if isinstance(resolved_database, Database):
        hr_authorization = HrAuthorization(
            CompanyAccessService(PostgresCorporateDirectory(resolved_database))
        )
        if hr_commands is None:
            hr_commands = HrApplicationService(
                PostgresHrUnitOfWork(resolved_database), hr_authorization
            )
        if hr_queries is None:
            hr_queries = HrQueryService(PostgresHrReader(resolved_database), hr_authorization)
        if hr_ingestion is None:
            hr_ingestion = HrIngestionService(
                hr_commands,
                hr_authorization,
                RegisteredRepGateway.from_json(
                    resolved_settings.hr_rep_profiles_json.get_secret_value()
                ),
            )
    if isinstance(resolved_database, Database):
        mdm_authorization = MdmAuthorization(
            CompanyAccessService(PostgresCorporateDirectory(resolved_database))
        )
        mdm_transactions = PostgresMdmUnitOfWork(resolved_database)
        if mdm_partners is None:
            mdm_partners = BusinessPartnerService(mdm_transactions, mdm_authorization)
        if mdm_banking is None:
            mdm_banking = BankingService(mdm_transactions, mdm_authorization)
    if fiscal_artifact_storage is None and resolved_settings.import_storage_access_key:
        fiscal_artifact_storage = MinioStorage(resolved_settings)
    if resolved_fiscal_documents is not None and fiscal_artifact_storage is not None:
        resolved_fiscal_document_storage = FiscalDocumentStorageService(
            resolved_fiscal_documents,
            fiscal_artifact_storage,
        )
    if product_barcodes is None and isinstance(resolved_database, Database):
        product_barcodes = ProductBarcodeService(
            PostgresProductBarcodes(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            ProductAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if product_lifecycle is None and isinstance(resolved_database, Database):
        product_lifecycle = ProductLifecycleService(
            PostgresProductLifecycle(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            ProductAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    resolved_product_updates = product_updates
    if resolved_product_updates is None and isinstance(resolved_database, Database):
        resolved_product_updates = ProductUpdateService(
            PostgresProductUpdates(resolved_database),
            ProductAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    resolved_product_creation = product_creation
    if resolved_product_creation is None and isinstance(resolved_database, Database):
        resolved_product_creation = ProductCreationService(
            PostgresProductCreation(
                resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
            ),
            ProductAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_product_queries is None and isinstance(resolved_database, Database):
        resolved_product_queries = ProductQueries(
            PostgresProductDirectory(resolved_database),
            ProductAuthorization(
                CompanyAccessService(PostgresCorporateDirectory(resolved_database))
            ),
        )
    if resolved_company_query_service is None and isinstance(resolved_database, Database):
        resolved_company_query_service = ListCompaniesService(
            PostgresCorporateDirectory(resolved_database)
        )
    if resolved_corporate_creation_service is None and isinstance(resolved_database, Database):
        resolved_corporate_creation_service = CorporateCreationService(
            PostgresCorporateCommandStore(
                resolved_database,
                idempotency_ttl_seconds=resolved_settings.idempotency_ttl_seconds,
            )
        )
    if resolved_corporate_hierarchy_service is None and isinstance(resolved_database, Database):
        resolved_corporate_hierarchy_service = CorporateHierarchyService(
            PostgresCorporateDirectory(resolved_database)
        )
    configure_logging(resolved_settings)
    operational_checks = server_readiness or compose_server_readiness(
        resolved_settings, resolved_database, security_context_resolver
    )
    analytics_service, analytical_database = analytics_queries, analytics_database
    if analytics_service is None and analytics_database is None and isinstance(resolved_database, Database):
        analytics_service, analytical_database = compose_analytics(resolved_database)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            if server_profile(resolved_settings):
                await operational_checks.require_ready()
            logger.info("application.started")
            yield
        finally:
            if analytical_database is not None:
                try:
                    await analytical_database.dispose()
                except Exception:
                    logger.error("analytics.shutdown_failed")
            await resolved_database.dispose()
            logger.info("application.stopped")

    application = CentralApi(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.analytics = analytics_service
    application.state.database = resolved_database
    application.state.server_readiness = operational_checks
    application.state.company_query_service = resolved_company_query_service
    application.state.corporate_creation_service = resolved_corporate_creation_service
    application.state.corporate_hierarchy_service = resolved_corporate_hierarchy_service
    application.state.security_context_resolver = security_context_resolver
    application.state.product_queries = resolved_product_queries
    application.state.product_creation = resolved_product_creation
    application.state.product_updates = resolved_product_updates
    application.state.product_lifecycle = product_lifecycle
    application.state.product_barcodes = product_barcodes
    application.state.imports = imports
    application.state.customer_queries = resolved_customer_queries
    application.state.customer_creation = resolved_customer_creation
    application.state.customer_updates = resolved_customer_updates
    application.state.customer_groups = resolved_customer_groups
    application.state.customer_duplicates = resolved_customer_duplicates
    application.state.customer_360 = resolved_customer_360
    application.state.procurement_suppliers = resolved_procurement_suppliers
    application.state.procurement_purchasing = resolved_procurement_purchasing
    application.state.procurement_goods_receipts = resolved_procurement_goods_receipts
    application.state.procurement_matching_commands = resolved_procurement_matching_commands
    application.state.procurement_matching_queries = resolved_procurement_matching_queries
    application.state.procurement_matching_governance = resolved_procurement_matching_governance
    application.state.procurement_cockpit = resolved_procurement_cockpit
    application.state.fiscal_documents = resolved_fiscal_documents
    application.state.fiscal_operations = resolved_fiscal_operations
    application.state.fiscal_receiving_reconciliation = resolved_fiscal_receiving_reconciliation
    application.state.inbound_fiscal_documents = resolved_inbound_fiscal_documents
    application.state.fiscal_document_storage = resolved_fiscal_document_storage
    application.state.fiscal_cockpit = resolved_fiscal_cockpit
    application.state.finance_payables = resolved_finance_payables
    application.state.finance_treasury = resolved_finance_treasury
    application.state.finance_treasury_queries = resolved_finance_treasury_queries
    application.state.finance_reconciliation = resolved_finance_reconciliation
    application.state.finance_cash_flow = resolved_finance_cash_flow
    application.state.finance_cockpit = resolved_finance_cockpit
    application.state.inventory_queries = resolved_inventory_queries
    application.state.inventory_creation = resolved_inventory_creation
    application.state.inventory_adjustments = resolved_inventory_adjustments
    application.state.inventory_availability = resolved_inventory_availability
    application.state.inventory_reservation_queries = resolved_inventory_reservation_queries
    application.state.inventory_reservations = resolved_inventory_reservations
    application.state.pricing_catalogue = resolved_pricing_catalogue
    application.state.pricing_resolution = resolved_pricing_resolution
    application.state.pricing_simulation = resolved_pricing_simulation
    application.state.pricing_snapshots = resolved_pricing_snapshots
    application.state.production_cockpit = resolved_production_cockpit
    application.state.sales_channel_cockpit = resolved_sales_channel_cockpit
    application.state.wms_operations_cockpit = resolved_wms_operations_cockpit
    application.state.wms_picking_waves = resolved_wms_picking_waves
    application.state.wms_picking_tasks = resolved_wms_picking_tasks
    application.state.wms_packing = resolved_wms_packing
    application.state.workflow_definitions = resolved_workflow_definitions
    application.state.workflow_instances = resolved_workflow_instances
    application.state.workflow_approvals = resolved_workflow_approvals
    application.state.workflow_decisions = resolved_workflow_decisions
    application.state.sales_quotes = resolved_sales_quotes
    application.state.sales_quote_lifecycle = resolved_sales_quote_lifecycle
    application.state.sales_discount_approvals = resolved_sales_discount_approvals
    application.state.sales_order_conversion = resolved_sales_order_conversion
    application.state.sales_orders = resolved_sales_orders
    application.state.sales_order_reservations = resolved_sales_order_reservations
    application.state.sales_order_cancellation = resolved_sales_order_cancellation
    register_error_handlers(application)
    application.state.hr_commands = hr_commands
    application.state.hr_queries = hr_queries
    application.state.hr_ingestion = hr_ingestion
    application.include_router(hr_router)
    application.add_middleware(HrNoStoreMiddleware)
    application.state.mdm_partners = mdm_partners
    application.state.mdm_banking = mdm_banking
    application.include_router(mdm_router)
    application.add_middleware(MdmNoStoreMiddleware)
    if isinstance(resolved_database, Database):
        payroll = compose_payroll(
            resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds
        )
        application.state.payroll_configuration = payroll.configuration
        application.state.payroll_enrollments = payroll.enrollments
        application.state.payroll_periods = payroll.periods
        application.state.payroll_batches = payroll.batches
        application.state.payroll_queries = payroll.queries
        application.state.payroll_esocial = compose_esocial(resolved_database, ttl_seconds=resolved_settings.idempotency_ttl_seconds)
    application.include_router(payroll_router)
    application.include_router(esocial_router)
    application.add_middleware(PayrollNoStoreMiddleware)
    if isinstance(resolved_database, Database):
        application.state.system_settings = compose_settings(resolved_database, resolved_settings)
        application.state.settings_diagnostics = SettingsDiagnosticsService(
            application.state.system_settings.authorization, operational_checks
        )
    application.include_router(settings_router)
    application.add_middleware(SettingsNoStoreMiddleware)
    application.include_router(health_router)
    application.add_middleware(AnalyticsNoStoreMiddleware)
    application.include_router(analytics_router)
    application.include_router(admin_router)
    application.include_router(product_router)
    application.include_router(customer_router)
    application.include_router(procurement_router)
    application.include_router(fiscal_router)
    application.include_router(finance_router)
    application.include_router(inventory_router)
    application.include_router(pricing_router)
    application.include_router(production_router)
    application.include_router(wms_router)
    application.include_router(workflow_router)
    application.include_router(sales_router)
    application.include_router(session_router)
    application.include_router(import_router)
    mount_web(application)
    # Starlette wraps the last-added middleware first: Request ID must be outermost.
    application.add_middleware(CorrelationIdMiddleware)
    application.add_middleware(RequestIdMiddleware)
    return application


app = create_app()

__all__ = ["app", "create_app"]
