"""Receive multipart file bodies with checked disk spills before dependency parsing."""
from fastapi.params import File
from fastapi.routing import APIRoute


def stage_file_form(route, handler, *, source=False):
    files = [p for p in route.dependant.body_params if isinstance(p.field_info, File)]
    if not files:
        return handler

    async def receive(request):
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "multipart/form-data":
            return await handler(request)
        from app.services.fixed_append_upload import upload_form

        # Preserve Starlette's existing form limits and each endpoint's own
        # authorization, validation, and staging slots. A transport fragment
        # cannot be linked as an original even when uploaded by the extension.
        async with upload_form(request, bounded=False,
                               stage_sources=source and all(p.name != "chunk" for p in files)) as form:
            request._form = form
            return await handler(request)
    return receive


class UploadRoute(APIRoute):
    source = False

    def get_route_handler(self):
        return stage_file_form(self, super().get_route_handler(), source=self.source)


class ImportSourceRoute(UploadRoute):
    source = True
