from pydantic import BaseModel


class AssignedPantry(BaseModel):
    pantry_id: int
    code: str
    name: str


class StaffView(BaseModel):
    user_id: int
    name: str
    email: str
    role: str   # pantry_manager | attendant
    is_active: bool
    pantries: list[AssignedPantry]
