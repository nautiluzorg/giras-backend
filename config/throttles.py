from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class LoginRateThrottle(AnonRateThrottle):
    scope = 'login'


class AIGenerationRateThrottle(UserRateThrottle):
    scope = 'ai_generation'
