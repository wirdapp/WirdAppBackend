from rest_framework.throttling import UserRateThrottle


class AIChatThrottle(UserRateThrottle):
    """Per user rate limit of the chat endpoint (REST_FRAMEWORK DEFAULT_THROTTLE_RATES['ai_chat'])"""
    scope = 'ai_chat'

    def get_rate(self):
        # the dev settings empty the rates to disable rate limiting, no rate means no limit
        return self.THROTTLE_RATES.get(self.scope)
