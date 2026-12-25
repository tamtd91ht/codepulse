"""The preview of an import (docs/specs/38 §6): one proposal corrected, several moved, a long one
cut, before the import is sent for approval."""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.docstudio import ImportOut, _import_out, _locked_import, may_choose
from app.api.security import CurrentPrincipal, Principal
from app.docstudio import ai, kb, library, preview
from app.models import BizImport, BizSourceVersion

router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
Items = list[dict[str, Any]]


class PlaceIn(BaseModel):
    """Keys of places there are, or the names of new ones."""

    module: str = Field(min_length=1, max_length=kb.TITLE_MAX)
    function: str | None = Field(default=None, max_length=kb.TITLE_MAX)


class EditIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=kb.TITLE_MAX)
    code: str | None = Field(default=None, max_length=40)
    body: str | None = Field(default=None, max_length=kb.BODY_MAX)
    place: PlaceIn | None = None


class MoveIn(PlaceIn):
    ids: list[int] = Field(min_length=1, max_length=ai.MAX_ITEMS)


class CutIn(BaseModel):
    # The lines of the source at which a new item begins.
    lines: list[int] = Field(min_length=1, max_length=100)


def _changed(
    session: Session,
    principal: Principal,
    import_id: int,
    what: str,
    ids: list[int],
    work: Callable[[BizImport, Items, Items, dict[str, str]], Items],
) -> ImportOut:
    """`work` on the items of a locked import, all of it or nothing."""
    row = _locked_import(session, principal, import_id)
    may_choose(principal, row)
    items = [dict(i) for i in row.items or []]
    settled = [i for i in items if i["id"] in ids and i.get("stage") == "applied"]
    if settled:
        raise HTTPException(409, "mục thuộc gói đã duyệt vào kho")
    bp = row.business_project_id
    nodes = {n.key: n.name for n in library.nodes(session, bp)}
    try:
        out = work(row, items, kb.current_items(session, bp), nodes)
    except preview.NotAllowed as exc:
        raise HTTPException(422, str(exc)) from None
    if len(out) > ai.MAX_ITEMS:
        raise HTTPException(422, f"một import giữ tối đa {ai.MAX_ITEMS} mục")
    row.items = out
    audit(
        session,
        principal.user_id,
        f"docstudio.import.{what}",
        f"biz_import:{row.id}",
        business_project_id=bp,
        items=len(ids),
    )
    session.commit()
    return _import_out(session, principal, row)


@router.post("/docstudio/imports/{import_id}/items/move", response_model=ImportOut)
def move_items(
    import_id: int, body: MoveIn, principal: CurrentPrincipal, session: SessionDep
) -> ImportOut:
    def work(row: BizImport, items: Items, knowledge: Items, nodes: dict[str, str]) -> Items:
        given = {"module": body.module, "function": body.function}
        for item_id in dict.fromkeys(body.ids):
            items = preview.edit(items, item_id, given, knowledge, nodes)
        return items

    return _changed(session, principal, import_id, "move", body.ids, work)


@router.patch("/docstudio/imports/{import_id}/items/{item_id}", response_model=ImportOut)
def edit_item(
    import_id: int, item_id: int, body: EditIn, principal: CurrentPrincipal, session: SessionDep
) -> ImportOut:
    given = {
        k: v
        for k, v in body.model_dump(exclude_unset=True, exclude={"place"}).items()
        if v is not None or k == "code"
    }
    if body.place:
        given |= {"module": body.place.module, "function": body.place.function}

    def work(row: BizImport, items: Items, knowledge: Items, nodes: dict[str, str]) -> Items:
        return preview.edit(items, item_id, given, knowledge, nodes)

    return _changed(session, principal, import_id, "edit", [item_id], work)


@router.post("/docstudio/imports/{import_id}/items/{item_id}/cut", response_model=ImportOut)
def cut_item(
    import_id: int, item_id: int, body: CutIn, principal: CurrentPrincipal, session: SessionDep
) -> ImportOut:
    def work(row: BizImport, items: Items, knowledge: Items, nodes: dict[str, str]) -> Items:
        item = next((i for i in items if i["id"] == item_id), {})
        if preview.units(item):
            return preview.cut(items, item_id, body.lines, "", knowledge)
        at = item.get("at")
        # Only a version this very import took.
        taken = (row.input or {}).get("source_versions") or []
        found = None
        if at and at["version"] in taken:
            found = session.execute(
                select(BizSourceVersion.text, BizSourceVersion.meta).where(
                    BizSourceVersion.id == at["version"]
                )
            ).first()
        if found is None or found.text is None:
            raise preview.NotAllowed("nguồn của mục không còn nên không tách được")
        images = (found.meta or {}).get("images") or {}
        return preview.cut(items, item_id, body.lines, found.text, knowledge, images)

    return _changed(session, principal, import_id, "cut", [item_id], work)
