from .crud import DEPARTMENT, PROGRAM

urlpatterns = DEPARTMENT.urlpatterns() + PROGRAM.urlpatterns()
