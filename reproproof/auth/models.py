from datetime import datetime
from pydantic import BaseModel, Field, ValidationInfo, field_validator


class PasswordFields(BaseModel):
    @field_validator('password', 'confirmPassword', 'oldPassword', 'newPassword', check_fields=False)
    @classmethod
    def validate_password(cls, value, info: ValidationInfo):
        if not value.strip():
            raise ValueError('密码须包含非空白字符')
        # Java String.length counts UTF-16 code units, including surrogate pairs.
        length = len(value.encode('utf-16-le')) // 2
        minimum = 1 if info.field_name == 'confirmPassword' else 8
        if not minimum <= length <= 128:
            raise ValueError('密码长度应为8到128个字符')
        return value


class RegisterRequest(PasswordFields):
    phone: str = Field(pattern=r'^1[3-9][0-9]{9}$')
    password: str = Field(repr=False)
    confirmPassword: str = Field(repr=False)


class LoginRequest(PasswordFields):
    phone: str = Field(pattern=r'^1[3-9][0-9]{9}$')
    password: str = Field(repr=False)


class ChangePasswordRequest(PasswordFields):
    oldPassword: str = Field(repr=False)
    newPassword: str = Field(repr=False)
    confirmPassword: str = Field(repr=False)


class UserProfile(BaseModel):
    id: int | str
    phone: str | None = None
    createdAt: datetime
    principalId: str | None = None
    loginType: str | None = None
    displayName: str | None = None
    role: str | None = None
    model: dict | None = None


class LoginResponse(BaseModel):
    accessToken: str = Field(repr=False)
    tokenType: str = 'Bearer'
    expiresAt: datetime
    user: UserProfile


class APIKeyLoginRequest(BaseModel):
    provider: str = Field(default='deepseek', pattern=r'^deepseek$')
    apiKey: str = Field(min_length=16, max_length=512, repr=False)
    model: str | None = Field(default=None, min_length=1, max_length=160)

    @field_validator('apiKey')
    @classmethod
    def key_format(cls, value):
        if not value.isascii() or any(c.isspace() or ord(c) < 33 for c in value):
            raise ValueError('API Key 不能包含空白或控制字符')
        return value
