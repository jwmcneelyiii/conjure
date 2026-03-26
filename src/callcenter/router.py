from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from datetime import datetime
from src.db import get_callcenter_pool
import src.callcenter.queries as q

router = APIRouter(prefix="/callcenter", tags=["callcenter"])


class CreateAgentRequest(BaseModel):
    name: str
    email: str
    phone: Optional[str] = None
    user_id: Optional[str] = None


class CreateCustomerRequest(BaseModel):
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    company: Optional[str] = None


class CreateInquiryRequest(BaseModel):
    customer_id: str
    subject: str
    description: Optional[str] = None
    agent_id: Optional[str] = None
    priority: str = "normal"
    sla_due_at: Optional[datetime] = None


class UpdateInquiryStatusRequest(BaseModel):
    status: str
    agent_id: Optional[str] = None


@router.post("/agents")
async def create_agent(body: CreateAgentRequest):
    pool = await get_callcenter_pool()
    agent = await q.create_agent(pool, body.name, body.email, body.phone, body.user_id)
    return dict(agent)


@router.get("/agents")
async def get_agents():
    pool = await get_callcenter_pool()
    agents = await q.get_agents(pool)
    return [dict(a) for a in agents]


@router.post("/customers")
async def create_customer(body: CreateCustomerRequest):
    pool = await get_callcenter_pool()
    customer = await q.create_customer(pool, body.name, body.email, body.phone, body.company)
    return dict(customer)


@router.get("/customers")
async def get_customers():
    pool = await get_callcenter_pool()
    customers = await q.get_customers(pool)
    return [dict(c) for c in customers]


@router.post("/inquiries")
async def create_inquiry(body: CreateInquiryRequest):
    pool = await get_callcenter_pool()
    inquiry = await q.create_inquiry(
        pool, body.customer_id, body.subject, body.description,
        body.agent_id, body.priority, body.sla_due_at
    )
    return dict(inquiry)


@router.get("/inquiries")
async def get_inquiries(status: Optional[str] = None, agent_id: Optional[str] = None):
    pool = await get_callcenter_pool()
    inquiries = await q.get_inquiries(pool, status, agent_id)
    return [dict(i) for i in inquiries]


@router.put("/inquiries/{inquiry_id}/status")
async def update_inquiry_status(inquiry_id: str, body: UpdateInquiryStatusRequest):
    pool = await get_callcenter_pool()
    inquiry = await q.update_inquiry_status(pool, inquiry_id, body.status, body.agent_id)
    if not inquiry:
        raise HTTPException(status_code=404, detail="Inquiry not found")
    return dict(inquiry)
