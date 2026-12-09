from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class LoginRateThrottle(AnonRateThrottle):
    scope = 'login'


class RegistrationRateThrottle(AnonRateThrottle):
    scope = 'registration'


class PasswordResetRateThrottle(AnonRateThrottle):
    scope = 'password_reset'


class VoucherRateThrottle(UserRateThrottle):
    scope = 'voucher'


class AIGenerationRateThrottle(UserRateThrottle):
    scope = 'ai_generation'
