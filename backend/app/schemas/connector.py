from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class ConnectorCreate(BaseModel):
    type: str  # webhook | file_export | desktop_agent
    name: str = Field(min_length=1)
    config: dict = {}
    secret: Optional[str] = None  # webhook HMAC secret; stored server-side
    enabled: bool = True
    # A webhook may ask MediScan to make its signing secret; it is returned once.
    generate_secret: bool = False


class ConnectorUpdate(BaseModel):
    name: Optional[str] = None
    config: Optional[dict] = None
    secret: Optional[str] = None  # "" removes the signing secret
    enabled: Optional[bool] = None


class ConnectorOut(BaseModel):
    id: str
    type: str
    name: str
    config: dict = {}
    enabled: bool
    has_secret: bool = False
    created_at: datetime
    # Only in the response that created or rotated it: copy it to the ERP now.
    secret: Optional[str] = None

    model_config = {"from_attributes": True}


class ConnectorTestOut(BaseModel):
    status: str
    ok: bool
    message: str
    response_code: Optional[int] = None
    response_body: Optional[str] = None
    attempts: int = 1


class DeliveryOut(BaseModel):
    id: str
    document_id: str
    connector_id: str
    status: str
    delivery_state: Optional[str] = None
    external_reference: Optional[str] = None
    connector_name: Optional[str] = None
    connector_type: Optional[str] = None
    response_code: Optional[int] = None
    response_body: Optional[str] = None
    # A failed delivery's reason in plain words (webhook.delivery_message); the
    # raw error stays in the server's records, never shown to the person.
    message: Optional[str] = None
    attempts: int
    created_at: datetime

    model_config = {"from_attributes": True}

    def plain(self, connector_type: Optional[str]) -> "DeliveryOut":
        from app.services.connectors.webhook import delivery_message

        self.message = delivery_message(connector_type, self.status, self.delivery_state,
                                        self.response_code, self.response_body, self.external_reference)
        if self.message:
            self.response_body = self.message
        return self


# --- Desktop agent ---
class AgentPairRequest(BaseModel):
    code: str


class AgentToken(BaseModel):
    agent_token: str
    connector_id: str


class AgentDelivery(BaseModel):
    id: str
    document_id: str
    payload: Any
