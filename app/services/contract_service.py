import hashlib
import io
import uuid
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.enums import UserRole
from app.db.models import Assignment, Contract, ReviewRun, User
from app.errors import AppError
from app.schemas.contracts import validate_date_range
from app.services.storage import FileStorage, new_storage_key

ALLOWED_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def validate_upload(filename: str, content: bytes, max_bytes: int) -> tuple[str, str]:
    base = Path(filename.replace("\\", "/")).name
    ext = Path(base).suffix.lower()
    if not base or ext not in ALLOWED_TYPES:
        raise AppError("unsupported_file_type", "Only PDF and DOCX files are supported.", 415)
    if len(content) == 0:
        raise AppError("empty_file", "Uploaded file is empty.", 422)
    if len(content) > max_bytes:
        raise AppError("file_too_large", "Uploaded file exceeds the size limit.", 413)
    if ext == ".pdf":
        if b"%PDF-" not in content[:1024]:
            raise AppError("invalid_file_content", "File content is not a valid PDF.", 415)
    else:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            raise AppError("invalid_file_content", "File content is not a valid DOCX.", 415)
        if "word/document.xml" not in names:
            raise AppError("invalid_file_content", "File content is not a valid DOCX.", 415)
    return ext, ALLOWED_TYPES[ext]


def _clean_text_field(value: str, field: str, max_len: int) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise AppError("validation_error", f"{field} must not be blank.", 422)
    if len(cleaned) > max_len:
        raise AppError("validation_error", f"{field} is too long.", 422)
    return cleaned


async def create_contract(
    session: AsyncSession,
    *,
    admin: User,
    settings: Settings,
    storage: FileStorage,
    title: str,
    vendor_name: str,
    effective_date: date | None,
    expiry_date: date | None,
    filename: str,
    content: bytes,
) -> Contract:
    title = _clean_text_field(title, "title", 300)
    vendor_name = _clean_text_field(vendor_name, "vendor_name", 200)
    try:
        validate_date_range(effective_date, expiry_date)
    except ValueError as exc:
        raise AppError("validation_error", str(exc), 422)

    ext, mime_type = validate_upload(filename, content, settings.max_upload_bytes)
    storage_key = new_storage_key(ext.lstrip("."))
    storage.save_bytes(storage_key, content)

    contract = Contract(
        title=title,
        vendor_name=vendor_name,
        effective_date=effective_date,
        expiry_date=expiry_date,
        created_by=admin.id,
        original_filename=Path(filename.replace("\\", "/")).name,
        storage_key=storage_key,
        mime_type=mime_type,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    session.add(contract)
    try:
        await session.flush()
    except Exception:
        storage.delete(storage_key)
        raise
    await session.refresh(contract)
    return contract


def _visible_contract_filters(user: User, contract_id: uuid.UUID | None = None):
    conditions = [Contract.deleted_at.is_(None)]
    if contract_id is not None:
        conditions.append(Contract.id == contract_id)
    return conditions


async def list_contracts(
    session: AsyncSession, user: User, limit: int, offset: int
) -> tuple[list[Contract], int]:
    conditions = _visible_contract_filters(user)
    stmt = select(Contract).where(*conditions)
    count_stmt = select(func.count()).select_from(Contract).where(*conditions)
    if user.role != UserRole.admin:
        stmt = stmt.join(Assignment, Assignment.contract_id == Contract.id).where(
            Assignment.reviewer_id == user.id
        )
        count_stmt = count_stmt.join(Assignment, Assignment.contract_id == Contract.id).where(
            Assignment.reviewer_id == user.id
        )
    total = await session.scalar(count_stmt) or 0
    rows = await session.execute(
        stmt.order_by(Contract.created_at.desc(), Contract.id.desc()).limit(limit).offset(offset)
    )
    return list(rows.scalars().all()), total


async def get_contract_or_404(
    session: AsyncSession, user: User, contract_id: uuid.UUID
) -> Contract:
    stmt = select(Contract).where(*_visible_contract_filters(user, contract_id))
    if user.role != UserRole.admin:
        stmt = stmt.join(Assignment, Assignment.contract_id == Contract.id).where(
            Assignment.reviewer_id == user.id
        )
    contract = await session.scalar(stmt)
    if contract is None:
        raise AppError("not_found", "Contract not found.", 404)
    return contract


async def update_contract(
    session: AsyncSession, contract_id: uuid.UUID, fields: dict[str, object]
) -> Contract:
    contract = await session.scalar(
        select(Contract).where(Contract.id == contract_id, Contract.deleted_at.is_(None))
    )
    if contract is None:
        raise AppError("not_found", "Contract not found.", 404)

    for key in ("title", "vendor_name", "effective_date", "expiry_date"):
        if key in fields:
            setattr(contract, key, fields[key])
    try:
        validate_date_range(contract.effective_date, contract.expiry_date)
    except ValueError as exc:
        raise AppError("validation_error", str(exc), 422)
    contract.updated_at = datetime.now(UTC)
    await session.flush()
    await session.refresh(contract)
    return contract


async def delete_contract(
    session: AsyncSession, contract_id: uuid.UUID, storage: FileStorage
) -> None:
    contract = await session.scalar(
        select(Contract).where(Contract.id == contract_id, Contract.deleted_at.is_(None))
    )
    if contract is None:
        raise AppError("not_found", "Contract not found.", 404)

    run_count = await session.scalar(
        select(func.count()).select_from(ReviewRun).where(ReviewRun.contract_id == contract_id)
    )
    files_to_delete: list[str] = []
    if (run_count or 0) == 0:
        files_to_delete = [contract.storage_key]
        if contract.canonical_key:
            files_to_delete.append(contract.canonical_key)
        await session.delete(contract)
    else:
        contract.deleted_at = datetime.now(UTC)
    await session.commit()

    for key in files_to_delete:
        storage.delete(key)


async def list_assignments(session: AsyncSession, contract_id: uuid.UUID) -> list[Assignment]:
    contract = await session.scalar(
        select(Contract.id).where(Contract.id == contract_id, Contract.deleted_at.is_(None))
    )
    if contract is None:
        raise AppError("not_found", "Contract not found.", 404)
    rows = await session.execute(
        select(Assignment)
        .where(Assignment.contract_id == contract_id)
        .order_by(Assignment.assigned_at, Assignment.reviewer_id)
    )
    return list(rows.scalars().all())


async def assign_reviewer(
    session: AsyncSession, contract_id: uuid.UUID, reviewer_id: uuid.UUID, admin: User
) -> None:
    contract = await session.scalar(
        select(Contract.id).where(Contract.id == contract_id, Contract.deleted_at.is_(None))
    )
    if contract is None:
        raise AppError("not_found", "Contract not found.", 404)
    reviewer = await session.scalar(select(User).where(User.id == reviewer_id))
    if reviewer is None:
        raise AppError("not_found", "Reviewer not found.", 404)
    if reviewer.role != UserRole.reviewer or not reviewer.is_active:
        raise AppError("invalid_reviewer", "Assigned user must be an active reviewer.", 422)
    existing = await session.scalar(
        select(Assignment).where(
            Assignment.contract_id == contract_id, Assignment.reviewer_id == reviewer_id
        )
    )
    if existing is None:
        session.add(
            Assignment(contract_id=contract_id, reviewer_id=reviewer_id, assigned_by=admin.id)
        )
        await session.flush()


async def unassign_reviewer(
    session: AsyncSession, contract_id: uuid.UUID, reviewer_id: uuid.UUID
) -> None:
    contract = await session.scalar(
        select(Contract.id).where(Contract.id == contract_id, Contract.deleted_at.is_(None))
    )
    if contract is None:
        raise AppError("not_found", "Contract not found.", 404)
    assignment = await session.scalar(
        select(Assignment).where(
            Assignment.contract_id == contract_id, Assignment.reviewer_id == reviewer_id
        )
    )
    if assignment is not None:
        await session.delete(assignment)
        await session.flush()


async def list_active_reviewers(
    session: AsyncSession, limit: int, offset: int
) -> tuple[list[User], int]:
    base = select(User).where(User.role == UserRole.reviewer, User.is_active.is_(True))
    count_q = (
        select(func.count())
        .select_from(User)
        .where(User.role == UserRole.reviewer, User.is_active.is_(True))
    )
    total = await session.scalar(count_q) or 0
    rows = await session.execute(base.order_by(User.full_name, User.id).limit(limit).offset(offset))
    return list(rows.scalars().all()), total
