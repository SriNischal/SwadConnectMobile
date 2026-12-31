"""Internal human response routing, not emergency response or automatic case resolution."""
from typing import Literal
from fastapi import APIRouter,Depends,Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel,Field
from .security import actor
from .db import transaction,one,now,audit
from .validation import fail,text

router=APIRouter(tags=["Support triage"],dependencies=[Depends(HTTPBearer(auto_error=False))])
Queue=Literal["finance","operations","safety_review","onboarding","privacy","customer_support"]
Sla=Literal["waiting","overdue","responded","resolved"]
QUEUE_SQL="coalesce(st.queue,swad_support_queue(t.subject))"
DUE_SQL="(t.at+coalesce(st.target_minutes,swad_support_target(swad_support_queue(t.subject)))*60000)"
class RouteInput(BaseModel):
    queue:Queue
    target_minutes:int=Field(ge=5,le=10080)
    note:str=Field(min_length=5,max_length=500)
    confirmed:bool

@router.post("/admin/support/{ticket_id}/route")
def route_ticket(ticket_id:int,body:RouteInput,request:Request):
    note=text(body.note,500,True)
    if not body.confirmed or len(note)<5:fail("Confirm the internal routing decision and provide a note")
    with transaction(True) as db:
        u=actor(db,request,"admin")
        t=one(db,"SELECT id,status FROM tickets WHERE id=? FOR UPDATE",(ticket_id,))
        if not t:fail("Ticket not found",404)
        if t["status"]!="open":fail("Only open tickets can be rerouted",409)
        if body.queue!="safety_review" and one(db,"SELECT 1 FROM support_work WHERE ticket_id=? AND kind='fraud_appeal'",(ticket_id,)):fail("Safety appeals remain in safety review",409)
        db.execute("""INSERT INTO support_triage VALUES(?,?,?,?,?,?)
            ON CONFLICT(ticket_id) DO UPDATE SET queue=excluded.queue,target_minutes=excluded.target_minutes,
              note=excluded.note,updated_by=excluded.updated_by,updated_at=excluded.updated_at""",
            (ticket_id,body.queue,body.target_minutes,note,u["id"],now()))
        db.execute("UPDATE support_work SET version=version+1,updated_at=? WHERE ticket_id=?",(now(),ticket_id))
        audit(db,u["id"],f"Support ticket #{ticket_id} routed to {body.queue}; response target {body.target_minutes} minutes")
        return {"ok":True}
