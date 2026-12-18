"""Register multi-method gateway endpoints with one OpenAPI ID per method."""
from fastapi import HTTPException


def method_routes(router, path, *, methods):
    # FastAPI derives one operation ID per route. Separate routes keep the
    # original handler, including all per-method IAM and dispatch decisions.
    allow = ", ".join(methods)

    class MethodRoute(router.route_class):
        async def handle(self, scope, receive, send):
            # Starlette dispatches a method mismatch to the first partial
            # match. Advertise the whole set, as the unsplit route did.
            if scope["method"] not in self.methods:
                raise HTTPException(status_code=405, headers={"Allow": allow})
            await super().handle(scope, receive, send)

    def register(endpoint):
        for method in methods:
            router.add_api_route(path, endpoint, methods=[method], route_class_override=MethodRoute)
        return endpoint

    return register
