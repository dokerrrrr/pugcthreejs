# Текстурные рендеры и сравнение формы

Рекомендуемые версии: **Meridian-Site**, **Floating Planes B**, **исправленный Saffron Crescent C**. Ниже рендеры штатных материалов в браузере, не кадры игрового клиента.

| Версия | Текстурные виды | Независимое сравнение геометрии |
| --- | --- | --- |
| A, замороженная | [спереди](A/previews/front.webp), [сзади](A/previews/rear.webp), [на острове, нижнее мощение частично скрыто](A/previews/site.webp) | [референс](A/previews/neutral-reference.webp), [карта](A/previews/neutral-native.webp) |
| **A-site** | [спереди на острове](A-site/previews/front-site.webp), [сзади на острове](A-site/previews/rear-site.webp) | [сдвиг 23 объектов и замер открытого мощения](A-site/surface-clearance.json); не новая заявка в исходном сравнении |
| **B** | [со стороны террасы](B/previews/terrace-approach.webp), [ряд рам](B/previews/frame-rhythm.webp), [ракурс из визуального обзора](B/previews/accessible-eye.webp) | [референс](B/previews/neutral-reference.webp), [карта](B/previews/neutral-native.webp) |
| C-first, тест геометрии не пройден | [внутренняя дуга](C-first/previews/open-crescent.webp), [наружный экран](C-first/previews/outer-screen.webp), [план](C-first/previews/plan.webp) | [референс](C-first/previews/neutral-reference.webp), [карта](C-first/previews/neutral-native.webp) |
| **C, исправленная** | [внутренняя дуга](C/previews/open-crescent.webp), [наружный экран](C/previews/outer-screen.webp), [план](C/previews/plan.webp), [на острове](C/previews/fixed-site.webp) | [референс](C/previews/neutral-reference.webp), [карта](C/previews/neutral-native.webp) |

Нейтральные панели показывают силуэт и другие геометрические признаки, а не материалы. В каждом `previews.json` сохранены хеши исходного PNG, WebP и одинаковых декодированных RGBA. Для B первые два изображения совпадают с кадрами [повторного независимого просмотра той же неизменённой карты](B/optical-review.json); они не выдаются за первоначальные кадры. Третий ракурс по хешу совпадает с кадром [первого просмотра](B/optical-review-first.json). Кадры в обоих просмотрах сделаны автором карты.
