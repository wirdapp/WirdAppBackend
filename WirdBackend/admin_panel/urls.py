from django.urls import include
from django.urls import path
from . import views, member_views, stats_service
from .stats_views import StatsView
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
    path('leaderboard/', member_views.Leaderboard.as_view(), name='leaderboard'),
    path(r'results/', member_views.ContestOverallResultsView.as_view(), name='ContestResultsView'),
    path(r'results/<str:user_id>', member_views.UserResultsView.as_view(), name='ContestResultsView'),
    path('stats/overview/', StatsView.as_view(stats=stats_service.contest_overview), name='stats_overview'),
    path('stats/members/', StatsView.as_view(
        stats=stats_service.members_stats,
        params={'search': 'search', 'ordering': 'ordering', 'group': 'group_id', 'page': 'page',
                'page_size': 'page_size'}), name='stats_members'),
    path('stats/members/<str:member_id>/', StatsView.as_view(stats=stats_service.member_detail_stats),
         name='stats_member_detail'),
    path('stats/criteria/', StatsView.as_view(stats=stats_service.criteria_stats), name='stats_criteria'),
    path('stats/groups/', StatsView.as_view(stats=stats_service.groups_stats), name='stats_groups'),
    path('stats/countries/', StatsView.as_view(stats=stats_service.countries_stats), name='stats_countries'),
    path('ai/', include('ai_assistant.urls')),
]
