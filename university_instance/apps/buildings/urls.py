from .crud import BUILDING, CAMPUS, TRANSFER

urlpatterns = CAMPUS.urlpatterns() + BUILDING.urlpatterns() + TRANSFER.urlpatterns()
