"""Settings sent over a private worker pipe, including the credentials the worker needs."""


def worker_settings(settings):
    configuration = settings.model_dump(mode="json", by_alias=True)
    configuration["TYPESAFE_API_KEY"] = settings.typesafe_api_key.get_secret_value()
    configuration["CHAT_API_KEY"] = settings.chat_api_key.get_secret_value()
    return configuration
