from books import share_preview, website_wechat, phone_login
from django.contrib import admin
from django.urls import path
from books import backgrounds as bg
from books import native_reader as nr
from books import profile_views as pv
from books import views as v
from books import qr_login as qr, console as c
from books import creator_review as cr
from books import miniapp_login as miniapp_pc
from books import miniapp_login as miniapp_admin
from books import wechat_share
urlpatterns=[
 path('ebook/phone/start/', phone_login.start),
 path('ebook/phone/<str:pk>/status/', phone_login.status),
 path('ebook/phone/<str:pk>/consume/', phone_login.consume),
 path('ebook/wechat/website/start/', website_wechat.start, name='ebook-website-wechat-start'),
 path('ebook/wechat/website/bind/', website_wechat.bind, name='ebook-website-wechat-bind'),
 path('ebook/wechat/website/callback/', website_wechat.callback, name='ebook-website-wechat-callback'),
 path('ebook/read/<uuid:key>/cover/<uuid:asset_id>.jpg', share_preview.cover),
 path('ebook/read/<uuid:key>/cover/<uuid:asset_id>/', share_preview.cover),
 path('ebook/api/creator-license-ocr/', miniapp_admin.creator_license_ocr),
 path('ebook/api/miniapp/creator-application/', miniapp_admin.creator_application),
 path('ebook/api/miniapp-admin/applications/', miniapp_admin.applications),
 path('ebook/api/miniapp-admin/applications/<int:pk>/license/', miniapp_admin.application_license),
 path('ebook/api/miniapp-admin/applications/<int:pk>/decision/', miniapp_admin.application_decision),
 path('ebook/api/miniapp-pc/start/', miniapp_pc.start),
 path('ebook/api/miniapp-pc/<str:pk>/status/', miniapp_pc.status),
 path('ebook/api/miniapp-pc/<str:pk>/cancel/', miniapp_pc.cancel),
 path('ebook/api/miniapp-pc/<str:pk>/consume/', miniapp_pc.consume),
 path('ebook/api/miniapp-pc/<str:pk>/inspect/', miniapp_pc.inspect),
 path('ebook/api/miniapp-pc/<str:pk>/confirm/', miniapp_pc.confirm),
 path('ebook/studio/creator-application/', cr.apply, name='ebook-creator-apply'),
 path('ebook/console/creator-applications/', cr.queue, name='ebook-creator-review'),
 path('ebook/console/creator-applications/<int:pk>/license/', cr.license_file, name='ebook-creator-license'),
 path('ebook/console/creator-applications/<int:pk>/decision/', cr.decide, name='ebook-creator-decide'),
 path('ebook/backgrounds/',bg.library_page),
 path('ebook/api/backgrounds/',bg.library),
 path('ebook/api/backgrounds/<uuid:pk>/',bg.detail),
 path('ebook/background/<uuid:pk>/',bg.image),
 path('ebook/api/native/books/<uuid:pk>/',nr.own_book),
 path('ebook/api/native/read/<uuid:key>/',nr.shared_book),
 path('ebook/native/image/<uuid:pk>/',nr.owner_image),
 path('ebook/profile/',pv.profile_page),
 path('ebook/api/profile/',pv.personal_profile),
 path('ebook/avatar/<int:uid>/',pv.avatar_file),
 path('ebook/studio/',v.studio),path('ebook/console/',v.console_page),
 path('ebook/api/qr/start/',qr.start),
 path('ebook/api/qr/<str:pk>/status/',qr.poll),
 path('ebook/api/qr/<str:pk>/consume/',qr.consume),
 path('ebook/api/qr/<str:pk>/cancel/',qr.cancel),
 path('ebook/api/qr/<str:pk>/inspect/',qr.inspect),
 path('ebook/api/qr/<str:pk>/confirm/',qr.confirm),
 path('ebook/api/console/overview/',c.overview),
 path('ebook/api/console/users/',c.users),
 path('ebook/api/console/users/<int:uid>/',c.update_user),
 path('ebook/api/console/tiers/',c.tiers),
 path('ebook/api/console/audit/',c.audit),
 path('ebook/',v.landing),path('ebook/read/<uuid:key>/', share_preview.reader),
 path('ebook/login/',v.login_page),path('ebook/bridge/',v.bridge),
 path('ebook/admin/',admin.site.urls),path('ebook/api/health/',v.health),
 path('ebook/api/wechat-login/',v.wechat_login),path('ebook/api/me/',v.me),path('ebook/api/profile/consent/',v.profile_consent),
 path('ebook/api/logout/',v.signout),path('ebook/api/bridge/',v.bridge_create),
 path('ebook/api/books/',v.books),path('ebook/api/books/<uuid:pk>/',v.book_detail),
 path('ebook/api/books/<uuid:pk>/upload/',v.upload),
 path('ebook/api/books/<uuid:pk>/pages/<uuid:page_id>/',v.delete_page),
 path('ebook/api/books/<uuid:pk>/publish/',v.publish),
 path('ebook/api/read/<uuid:key>/card/',share_preview.card),
 path('ebook/api/read/<uuid:key>/signature/',wechat_share.signature),
 path('ebook/api/read/<uuid:key>/share/',v.forward_book),
 path('ebook/api/read/<uuid:key>/',v.read_book),path('ebook/image/<uuid:pk>/',v.image_file),
 path('ebook/api/tiers/',v.tiers),path('ebook/api/users/',v.users),path('ebook/api/users/<int:uid>/membership/',v.membership),
]
