from django.urls import include
from django.urls import path
from . import views, member_views, stats_views
from rest_framework_nested import routers

router = routers.DefaultRouter()

router.register(r'criteria', views.ContestCriterionView, basename='ContestCriterionView')
router.register(r'export_results', views.ExportJobViewSet, basename='export_jobs')
router.register(r'sections', views.SectionView, basename='Section')
router.register(r'members', views.ContestMembersView, basename='Contest Members')
router.register(r'point_records/(?P<user_id>[0-9a-f-]+)/(?P<date>\d{4}-\d{2}-\d{2})',
                member_views.MemberPointRecordViewSet, basename='Members Point Records')
router.register(r'groups', views.GroupView, basename='groups')
groups_router = routers.NestedSimpleRouter(router, r'groups', lookup='group')
groups_router.register(r'members', views.ContestPersonGroupView, basename='group_members')

urlpatterns = [
    path('', include(router.urls)),
    path('', include(groups_router.urls)),
    path('edit_contest/', views.ContestView.as_view()),
    path('duplicate/', views.DuplicateContestView.as_view(), name='duplicate_contest'),
    path('leaderboard/', member_views.Leaderboard.as_view(), name='leaderboard'),
    path(r'results/', member_views.ContestOverallResultsView.as_view(), name='ContestResultsView'),
    path(r'results/<str:user_id>', member_views.UserResultsView.as_view(), name='ContestResultsView'),
    path('stats/overview/', stats_views.OverviewStatsView.as_view(), name='stats_overview'),
    path('stats/members/', stats_views.MembersStatsView.as_view(), name='stats_members'),
    path('stats/members/<str:member_id>/', stats_views.MemberDetailStatsView.as_view(), name='stats_member_detail'),
    path('stats/criteria/', stats_views.CriteriaStatsView.as_view(), name='stats_criteria'),
    path('stats/groups/', stats_views.GroupsStatsView.as_view(), name='stats_groups'),
    path('stats/countries/', stats_views.CountriesStatsView.as_view(), name='stats_countries'),
    path('ai/', include('ai_assistant.urls')),
]
