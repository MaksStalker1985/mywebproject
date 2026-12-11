"""Отзывы о продуктах: оценка 1–5 и текст. Платный продукт оценивают купившие,
бесплатный и условно-бесплатный — все вошедшие. Один отзыв на человека, его можно изменить."""
import logging

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from .models import Product, Review

log = logging.getLogger(__name__)


class ReviewForm(forms.ModelForm):
    rating = forms.TypedChoiceField(label=gettext_lazy("Оценка"), coerce=int, choices=[(i, str(i)) for i in range(5, 0, -1)],
                                    widget=forms.RadioSelect)

    class Meta:
        model = Review
        fields = ["rating", "text"]
        widgets = {"text": forms.Textarea(attrs={"rows": 4, "maxlength": 2000})}
        labels = {"text": gettext_lazy("Ваш отзыв")}


def _back(product):
    return redirect(product.get_absolute_url() + "#reviews")


@login_required
@require_POST
def review_submit(request, slug):
    product = get_object_or_404(Product, slug=slug)
    if not product.is_visible_to(request.user) or not product.can_review(request.user):
        messages.error(request, _("Оставить отзыв о платном продукте могут только купившие его."))
        return _back(product)
    existing = Review.objects.filter(product=product, user=request.user).first()
    form = ReviewForm(request.POST, instance=existing)
    if not form.is_valid():
        messages.error(request, _("Выберите оценку от 1 до 5."))
        return _back(product)
    review = form.save(commit=False)
    review.product, review.user = product, request.user
    review.language = (get_language() or "ru")[:2]
    review.verified = product.is_purchased_by(request.user)
    review.save()
    if existing is None:
        messages.success(request, _("Спасибо за отзыв!"))
        try:
            url = request.build_absolute_uri(reverse("dashboard:reviews"))
            send_mail(f"[TechVault] {product.title}: {review.rating}/5 — {request.user.username}",
                      f"{review.text}\n\n{url}", settings.DEFAULT_FROM_EMAIL, [settings.CONTACT_EMAIL])
        except Exception:
            log.exception("Не удалось отправить уведомление о новом отзыве")
    else:
        messages.success(request, _("Отзыв обновлён."))
    return _back(product)


@login_required
@require_POST
def review_delete(request, slug):
    product = get_object_or_404(Product, slug=slug)
    Review.objects.filter(product=product, user=request.user).delete()
    messages.success(request, _("Отзыв удалён."))
    return _back(product)
