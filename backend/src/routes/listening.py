"""Dual-striker correction readback and pair listening-board routes."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.enums import Role
from src.security import current_user, require
from src.schemas.listening import (
    ListeningInput, OrderItem, PairOrderInput, VerdictItem, WithdrawInput,
)
from src.services import listening as service


router = APIRouter(prefix="/runs/{run_id}", tags=["Dual-striker listening"])


@router.get("/correction")
def correction_readback(run_id: UUID, _user=Depends(current_user)):
    """两锤初判、倒谱差偏置、校正后判定与整件交班结论。"""
    return service.calibration(run_id)


@router.get("/release/listening-plan")
def listening_plan(
    run_id: UUID,
    capacity: Annotated[int, Query(ge=0, le=500)],
    _user=Depends(current_user),
):
    return service.plan(run_id, capacity)


@router.post("/listening/orders", response_model=OrderItem, status_code=201)
def admit_pair(run_id: UUID, data: PairOrderInput, user=Depends(require(Role.ANALYST))):
    return service.admit_pair(run_id, data, user["id"])


@router.put("/listening/sessions/{session_id}/record", response_model=VerdictItem)
def record_listening(run_id: UUID, session_id: str, data: ListeningInput,
                     user=Depends(require(Role.REVIEWER))):
    return service.record(run_id, session_id, data, user["id"])


@router.post("/listening/sessions/{session_id}/withdraw")
def withdraw_session(run_id: UUID, session_id: str, data: WithdrawInput,
                     user=Depends(require(Role.ANALYST))):
    return service.withdraw(run_id, session_id, data, user["id"])


@router.get("/listening/board")
def read_board(run_id: UUID, _user=Depends(current_user)):
    """补场与新对按确认先后的统一队列、场次状态与实听记录。"""
    return service.board(run_id)


@router.get("/listening/bells/{bell}")
def read_bell(run_id: UUID, bell: str, _user=Depends(current_user)):
    """单件铃回读：两锤初判、全部场次与实听记录。"""
    return service.bell_readback(run_id, bell)
