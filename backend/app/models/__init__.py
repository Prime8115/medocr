"""Import all models so SQLAlchemy's metadata is fully populated
(needed for create_all and Alembic autogenerate)."""
from app.models.partner import Partner
from app.models.organization import Organization, UserWorkspace
from app.models.shop import Shop
from app.models.user import User
from app.models.document import Document
from app.models.connector import Connector
from app.models.push_delivery import PushDelivery
from app.models.audit_log import AuditLog
from app.models.problem_report_review import ProblemReportReview
from app.models.inventory import InventoryItem
from app.models.job import OcrJob
from app.models.supplier_choice import SupplierChoice
from app.models.supplier_label import SupplierLabel
from app.models.document_correction import DocumentCorrection
from app.models.supplier_column_lesson import SupplierColumnLesson
from app.models.tally_export import TallyExport
from app.models.api_key import ApiKey
from app.models.hierarchy import ClientSoftware, Company, Customer, SoftwareProduct
from app.models.partner_portal import DocumentFieldMapping, PartnerBusinessType, PartnerDocument, PasswordReset
from app.models.partner_api import ApiAuthLog, PartnerApiClient, PartnerApiClientIp
from app.models.partner_scan import PartnerScan, ScanAttempt, ScanChange, ScanFile, ScanRecheck, ScanWebhook
from app.models.field_training import FieldTraining, FieldTrainingSample
from app.models.field_config import ClientFieldOverride, FieldDefinition, FieldSettingChange, SoftwareFieldSetting

__all__ = [
    "Partner", "Organization", "UserWorkspace", "Shop", "User", "Document", "Connector", "PushDelivery", "AuditLog", "ProblemReportReview", "InventoryItem", "OcrJob", "SupplierChoice",
    "SupplierLabel", "DocumentCorrection", "SupplierColumnLesson", "TallyExport", "ApiKey",
    "SoftwareProduct", "ClientSoftware", "Company", "Customer",
    "FieldDefinition", "SoftwareFieldSetting", "ClientFieldOverride", "FieldSettingChange",
    "PartnerBusinessType", "PartnerDocument", "DocumentFieldMapping", "PasswordReset",
    "PartnerApiClient", "PartnerApiClientIp", "ApiAuthLog",
    "PartnerScan", "ScanFile", "ScanAttempt", "ScanRecheck", "ScanChange", "ScanWebhook",
    "FieldTraining", "FieldTrainingSample",
]
