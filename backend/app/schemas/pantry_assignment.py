from pydantic import BaseModel


class AssignedPantry(BaseModel):
    pantry_id: int
    code: str
    name: str


class AttendantView(BaseModel):
    user_id: int
    name: str
    email: str
    is_active: bool
    pantries: list[AssignedPantry]
