# Butterfly Travel — Layihə Konteksti və Revizyon Tapşırığı

Bu sənəd sənin (Claude Code) bu layihə haqqında yaddaşın olmadığı üçün hazırlanıb.
Aşağıda əvvəlcə layihənin tam mimarisi, sonra görüləcək işlər var.

---

## 1. Layihə Haqqında

Butterfly Travel — Bakıda fəaliyyət göstərən bir səyahət agentliyinin (travel agency)
uçuş axtarış saytıdır. Sayt uçuş qiymətlərini göstərmir — istifadəçi marşrut/tarix
seçir, mövcud uçuşları görür, "Qiymət al" düyməsi ilə WhatsApp-a yönləndirilir və
qiyməti orada əldə edir.

- **Domen:** butterfly.az (DNS Cloudflare üzərindən idarə olunur)
- **Hosting:** DigitalOcean App Platform ($5 Basic plan)
- **Repo:** github.com/Efeeshme/travelagency-project (private)
- **Fallback URL:** butterfly-travel-rugnx.ondigitalocean.app

## 2. Texniki Stack

- Python 3.13, Django 4.2.28
- Gunicorn + WhiteNoise (static files)
- PostgreSQL (DigitalOcean managed dev database)
- django-ratelimit (axtarış endpoint-i üçün)
- Vanilla JS (frontend framework yoxdur, template-lər daxilində inline JS)

## 3. Fayl Strukturu

```
travel_project/          → Django settings, urls
core/                    → əsas app
  ├── models.py          → SiteSettings, PopularDestination
  ├── templates/core/
  │     ├── mainlanding.html   → ana səhifə (hero, how-it-works, populyar marşrutlar)
  │     └── landing.html       → axtarış səhifəsi (search card, nəticələr, IATA modal)
flights/                 → uçuş axtarış app-ı
  ├── services.py        → API inteqrasiyası (hazırda AmadeusService)
  └── views.py           → search_flights view (rate-limited)
```

**Modellər:**
- `SiteSettings` — whatsapp_number, office_phone, office_email, office_hours, office_address, office_map_url
- `PopularDestination` — origin_code, destination_code, origin_city, destination_city, price, currency, description, image_url

**Rate limiting (TOXUNMA, işləyir):**
```python
@ratelimit(key='header:x-forwarded-for', rate='20/h', method='GET', block=True)
```
DigitalOcean proxy arxasında olduğumuz üçün `key='ip'` işləmir — `X-Forwarded-For`
header-i vasitəsilə IP oxunur. Bu konfiqurasiyanı dəyişdirmə.

---

## 4. KRİTİK KONTEKST: Amadeus API artıq işləmir

Amadeus "Self-Service" portalı **17 iyul 2026-da rəsmi olaraq tam bağlanıb** (Amadeus-un
öz elanı). API key-lər deaktiv edilib, portal tamamilə əlçatmazdır. Bu, kodda bir
xəta deyil — hesab səviyyəsində bağlanmadır. `flights/services.py`-dəki
`AmadeusService` artıq işləməyəcək, nə qədər debug etsək də.

**Qərar: Duffel API-ya keçid edirik.**

Səbəb: Duffel özü-özünə (self-service) qeydiyyatlıdır, ani API key verir, sadə
Bearer token auth istifadə edir. Kiwi Tequila alternativ kimi düşünülməsin —
2026-da artıq açıq qeydiyyat qəbul etmir, yalnız dəvətlə partnyorluq.

Bizim ehtiyacımız yalnız **axtarışdır** (offer_requests → offers) — sifariş/bilet
yaratma (orders) lazım deyil, çünki qiymət WhatsApp üzərindən verilir.

### Duffel API — texniki detallar

- **Base URL:** `https://api.duffel.com`
- **Auth:** `Authorization: Bearer {DUFFEL_API_KEY}` header
- **Əlavə header:** `Duffel-Version: v2`, `Content-Type: application/json`, `Accept: application/json`
- **Test/Production ayrımı:** Amadeus-dakı kimi ayrı hostname yoxdur — token prefiksi
  ilə müəyyən olunur (`duffel_test_...` və ya `duffel_live_...`). Hər ikisi eyni
  base URL-ə gedir.
- **Axtarış axını:**
  1. `POST /air/offer_requests` — body-də `data.slices` (origin, destination,
     departure_date), `data.passengers` (adult sayı qədər `{"type": "adult"}`
     obyektləri), `data.cabin_class` (optional) göndərilir
  2. Cavabda `data.offers[]` gəlir — hər offer-in içində `slices[].segments[]`
     var (Amadeus-dakı `itineraries[].segments[]`-dən fərqli struktur, amma
     konseptual olaraq oxşardır)
  3. Hər segment-də: `origin.iata_code`, `destination.iata_code`,
     `departing_at`, `arriving_at`, `operating_carrier.name`,
     `operating_carrier_flight_number`, `duration` (ISO 8601) var
- Amadeus-dakı token-cache mexanizmi (`_get_token`) lazım deyil — Duffel-da
  OAuth token dance yoxdur, sadəcə statik API key.

### Görüləcək iş

1. `flights/services.py`-də `AmadeusService` class-ını `DuffelService` ilə əvəz et
   (və ya yenisini yaz, köhnəsini sil — dublikat saxlama)
2. `normalize_offers()` funksiyasını Duffel-ın response formatına uyğun yenidən yaz
   — sahə adları fərqlidir, strukturu diqqətlə uyğunlaşdır
3. Codeshare dedupe məntiqi (hazırkı `operating_carrier` bazlı) konseptual olaraq
   saxlanmalıdır, sahə adlarını Duffel-a uyğunlaşdır
4. Environment variables: `DUFFEL_API_KEY` əlavə et (DO-da manual əlavə ediləcək,
   sən kodda `os.environ.get('DUFFEL_API_KEY')` kimi oxu), köhnə `AMADEUS_*`
   dəyişənlərinə referansları sil
5. `flights/views.py`-dəki `search_flights` view-un strukturu (error handling,
   WhatsApp URL generation, rate limiting) DƏYİŞMƏSİN — yalnız `svc.search_offers()`
   çağırışının daxili işləməsi dəyişir
6. Timeout dəyərləri: axtarış üçün 30s saxla (Duffel adətən Amadeus-dan sürətli
   cavab verir, amma ehtiyat üçün saxla)

---

## 5. TAPŞIRIQ: Viza Marketinq Bölməsi

Şirkət partnyorları sayəsində sürətli viza əldəetmə xidməti təklif edir və bunu
saytda görünən şəkildə önə çıxarmaq istəyir.

### Header

Header-də diqqətçəkici, maraq oyadan bir mesaj olmalıdır — mövzusu: viza almaq
çətindir, amma bizim şirkət bunu edir. Ton cəsarətli və maraq oyandıran olsun,
amma konkret yalan rəqəm/faktlar uydurma (məs. "24 saatda" kimi dəqiq rəqəmlər
yalnız real olduğu halda yazılmalıdır — placeholder kimi ümumi, bold dil istifadə
et: "Ən sürətli viza həlli", "Partnyorlarımız sayəsində" və s.).

### Animasiyalı Modal

- Səhifə tam render olduqdan sonra (məs. 1–2 saniyə gecikmə ilə) avtomatik açılan
  bir modal
- Modal daxilindəki mətn animasiya ilə görünsün (typewriter effect və ya
  stagger/fade-in) — statik mətn kimi bir anda görünməsin
- Məzmun: partnyorlar sayəsində ən sürətli viza əldəetmə prosesi haqqında
  iddialı, diqqətçəkən açıqlama
- Modal bağlana bilməlidir (X düyməsi və ya overlay klik) və bir sessiyada
  bir dəfədən çox açılmamalıdır (məs. sessionStorage ilə)

Bütün mətnlər Azərbaycan dilində olmalıdır (saytın qalan hissəsi ilə eyni tonda).

---

## 6. TAPŞIRIQ: UI-ın Tam Yenidən Dizaynı

Sayt tam yenidən dizayn ediləcək. Bu barədə sənə rəng palitrası, mood, narrativ
təsvir vermirəm — bunları öz mühitindəki UI/frontend skill-lərindən istifadə edərək
özün müəyyən et.

**Qorunmalı olan (dəyişməsin):**
- WhatsApp CTA axını (bütün "Qiymət al" düymələri)
- Uçuş axtarış formu funksionallığı (IATA kod seçimi, tarix validasiyası,
  gedib-gəlmə/tək istiqamət tab-ları)
- `SiteSettings` və `PopularDestination` modellərindən gələn admin-editable məzmun
- Mobile responsive dizayn
- Rate limiting və backend məntiqi

**Sərbəst olan:**
- Rəng palitrası, tipografiya, layout, animasiyalar, komponent dizaynı — tam sərbəst

Dizayn qərarlarını verməzdən əvvəl mövcud template-ləri (`mainlanding.html`,
`landing.html`) oxu ki, hansı dinamik məlumatların (Django template tag-ları)
qorunmalı olduğunu bilsin.

---

## 7. Ümumi Qeydlər

- Hər böyük mərhələdən sonra commit et
- `requirements.txt`-ə Duffel üçün əlavə paket lazım deyil — sadəcə `requests`
  kifayətdir (artıq mövcuddur)
- DEBUG=False, SECRET_KEY, ALLOWED_HOSTS kimi production ayarlarına toxunma
- Yeni env variable (`DUFFEL_API_KEY`) DigitalOcean panelində mənim tərəfimdən
  əlavə ediləcək — sən yalnız kodda referans ver
