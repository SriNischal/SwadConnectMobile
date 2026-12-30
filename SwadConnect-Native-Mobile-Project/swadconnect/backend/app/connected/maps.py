"""India address lookup with server-side API key, minimal field masks and role/rate guards."""
from typing import Literal
import math,re
from urllib.parse import quote,urlencode
from fastapi import APIRouter,Request,Depends
from fastapi.security import HTTPBearer
from pydantic import BaseModel,Field
from .db import transaction
from .security import actor
from .api import throttle
from .validation import fail
from . import providers

router=APIRouter(prefix="/maps",tags=["Google Maps"],dependencies=[Depends(HTTPBearer(auto_error=False))])

def check(request,category,limit,roles):
    with transaction() as db:
        u=actor(db,request)
        if u["role"] not in roles:fail("Address lookup is not available for this account",403)
    throttle(request,category,limit)
    if not providers.maps_enabled():fail("Google Maps server key is not configured",503)

class Search(BaseModel):
    query:str=Field(min_length=3,max_length=200)
    session_token:str=Field(pattern=r"^[A-Za-z0-9_-]{16,36}$")
class Place(BaseModel):
    place_id:str=Field(pattern=r"^[A-Za-z0-9_-]{1,250}$")
    session_token:str=Field(pattern=r"^[A-Za-z0-9_-]{16,36}$")
class Geocode(BaseModel):
    address:str=Field(min_length=5,max_length=400)
class Point(BaseModel):
    lat:float=Field(ge=-90,le=90,allow_inf_nan=False)
    lng:float=Field(ge=-180,le=180,allow_inf_nan=False)

def normalized(parts,loc,formatted):
    def find(*types,short=False):
        for typ in types:
            for p in parts:
                if typ in p.get("types",[]):
                    v=p.get("shortText",p.get("short_name")) if short else p.get("longText",p.get("long_name"))
                    if v:return v
        return ""
    if find("country",short=True).upper()!="IN":fail("Select a delivery address in India",422)
    lat=loc.get("latitude",loc.get("lat"));lng=loc.get("longitude",loc.get("lng"))
    if not isinstance(lat,(float,int)) or not isinstance(lng,(float,int)) or not math.isfinite(lat) or not math.isfinite(lng) or not -90<=lat<=90 or not -180<=lng<=180:fail("Address has no mapped position",404)
    city=find("locality","postal_town","administrative_area_level_3","administrative_area_level_2")
    return {"location":{"city":city,"area":find("sublocality_level_1","sublocality","neighborhood","sublocality_level_2","route") or city,
      "state":find("administrative_area_level_1"),"pin":find("postal_code"),"coordinates":{"lat":lat,"lng":lng},"coordinateSource":"google"},"formattedAddress":formatted}

@router.post("/autocomplete")
def autocomplete(body:Search,request:Request):
    check(request,"maps-autocomplete",45,("customer","partner"))
    result=providers.http_json("https://places.googleapis.com/v1/places:autocomplete","POST",{"input":body.query.strip(),"includedRegionCodes":["in"],"languageCode":"en","sessionToken":body.session_token},{"X-Goog-Api-Key":providers.env("GOOGLE_MAPS_SERVER_KEY"),"X-Goog-FieldMask":"suggestions.placePrediction.placeId,suggestions.placePrediction.text.text"})
    return {"suggestions":[{"placeId":p["placeId"],"description":p["text"]["text"]} for x in result.get("suggestions",[])[:8] if (p:=x.get("placePrediction")) and p.get("placeId") and p.get("text",{}).get("text")]}

@router.post("/place")
def place(body:Place,request:Request):
    check(request,"maps-place",15,("customer","partner"))
    result=providers.http_json("https://places.googleapis.com/v1/places/"+quote(body.place_id,safe="")+"?"+urlencode({"sessionToken":body.session_token,"languageCode":"en"}),headers={"X-Goog-Api-Key":providers.env("GOOGLE_MAPS_SERVER_KEY"),"X-Goog-FieldMask":"formattedAddress,location,addressComponents"})
    return normalized(result.get("addressComponents",[]),result.get("location",{}),result.get("formattedAddress",""))

def geocode_result(params):
    result=providers.http_json("https://maps.googleapis.com/maps/api/geocode/json?"+urlencode({**params,"key":providers.env("GOOGLE_MAPS_SERVER_KEY"),"language":"en"}))
    if result.get("status")=="ZERO_RESULTS":fail("No address match found",404)
    if result.get("status")!="OK":fail("Google address lookup unavailable; check provider configuration",502)
    first=next(iter(result.get("results",[])),None)
    if not first:fail("No address match found",404)
    return normalized(first.get("address_components",[]),first.get("geometry",{}).get("location",{}),first.get("formatted_address",""))

@router.post("/geocode")
def geocode(body:Geocode,request:Request):
    check(request,"maps-geocode",10,("partner",))
    return geocode_result({"address":body.address,"components":"country:IN","region":"in"})

@router.post("/reverse")
def reverse(body:Point,request:Request):
    check(request,"maps-reverse",10,("customer","partner"))
    res=geocode_result({"latlng":f"{body.lat},{body.lng}"})
    res["location"].update(coordinates=body.model_dump(),coordinateSource="gps")
    return res
