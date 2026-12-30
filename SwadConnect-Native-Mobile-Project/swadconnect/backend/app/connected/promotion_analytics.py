"""Merchant-owned offer reporting using server-calculated, immutable order snapshots."""
from typing import Literal
from fastapi import APIRouter,Depends,Request
from fastapi.security import HTTPBearer
from .security import actor
from .db import transaction,rows,now
from .domain import own_restaurant

router=APIRouter(tags=["Promotion analytics"],dependencies=[Depends(HTTPBearer(auto_error=False))])

@router.get("/partner/promotions/performance")
def performance(request:Request,restaurant_id:int|None=None,period:Literal["week","month","quarter"]="month"):
    t=now();start=t-{"week":7,"month":30,"quarter":90}[period]*86400000
    with transaction() as db:
        u=actor(db,request,"partner");r=own_restaurant(db,u,restaurant_id)
        # Use historical snapshots even if an offer was later deleted. No fabricated
        # impression counts, incremental sales, attribution for old orders, or ROI.
        data=rows(db,"""WITH eligible AS (
            SELECT status,payload::jsonb p FROM orders WHERE restaurant_id=? AND created_at>=? AND created_at<=?
          ), attributed AS (
            SELECT status,p, p#>>'{merchantOffer,id}' offer_id, p#>>'{merchantOffer,title}' title,
              coalesce((p->>'merchantDiscount')::numeric,0) discount FROM eligible
          )
          SELECT offer_id,title,count(*) orders,
            count(*) FILTER(WHERE status='delivered') delivered,
            count(*) FILTER(WHERE status IN ('cancelled','rejected')) cancelled,
            count(*) FILTER(WHERE status NOT IN ('delivered','cancelled','rejected')) active,
            coalesce(sum(discount) FILTER(WHERE status='delivered'),0) discount,
            coalesce(sum((p#>>'{bill,items}')::numeric-discount) FILTER(WHERE status='delivered'),0) sales
          FROM attributed WHERE discount>0 AND p->>'campaignCode' IS NULL
          GROUP BY offer_id,title ORDER BY delivered DESC,offer_id NULLS LAST LIMIT 101""",(r["id"],start,t))
        # Page is aggregate by applied offer, including a legacy unattributed bucket.
        return dict(restaurantId=r["id"],fromAt=start,toAt=t,period=period,truncated=len(data)>100,
          items=[dict(offerId=int(x["offer_id"]) if x["offer_id"] is not None else None,title=x["title"] or "Earlier merchant discounts (unattributed)",
             orders=x["orders"],delivered=x["delivered"],cancelled=x["cancelled"],active=x["active"],
             discount=float(x["discount"]),netFoodSales=float(x["sales"])) for x in data[:100]])
