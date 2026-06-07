from typing import Any, Dict, Optional
from pydantic import BaseModel, ConfigDict

class ChatRequest(BaseModel):
    user_id: Optional[int]
    project_id: Optional[int]
    thread_id: Optional[str]
    message: str
    context: Optional[Dict[str, Any]] = None

class TaskCreate(BaseModel):
    user_id: Optional[int]
    project_id: Optional[int]
    spec: Dict[str, Any]

class TaskStatus(BaseModel):
    task_id: str
    status: str

class MemoryItem(BaseModel):
    id: Optional[int]
    project_id: Optional[int]
    kind: str
    content: str
    score: Optional[float]


class ToolRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    args: list[Any] = []
    kwargs: Dict[str, Any] = {}
    approval: bool = False
    task_id: Optional[str] = None
    project_id: Optional[int] = None
