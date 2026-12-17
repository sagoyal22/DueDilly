"""Import the entire core schema into the shared declarative registry."""

from src.database.base import Base
from src.database.models.documents import Company, CompanyDocument, Document
from src.database.models.financial import FinancialExtractionRun, FinancialRecord
from src.database.models.ingestion import (
    IngestionRun, RunPage, Statement, StatementDetection, StatementSet, TableBlock,
    TableCell, TableColumn, TableRow,
)
from src.database.models.validation import ValidationResult, ValidationResultRecord, ValidationRun, ValidationRunInput

__all__ = [
    "Base", "Company", "CompanyDocument", "Document", "FinancialExtractionRun",
    "FinancialRecord", "IngestionRun", "RunPage", "Statement", "StatementDetection",
    "StatementSet", "TableBlock", "TableCell", "TableColumn", "TableRow",
    "ValidationResult", "ValidationResultRecord", "ValidationRun", "ValidationRunInput",
]
