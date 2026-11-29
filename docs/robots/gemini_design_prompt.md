# 🎨 برومت Gemini لديزاينات موس

**الاستخدام:** في Gemini، الصق «البرومت الأساسي» وبعده اتجاه **ديزاين واحد** في كل رسالة. Gemini بيحافظ على التفاصيل أحسن لما الرسالة فيها ديزاين واحد.
اطلب الصور الأربعة لكل ديزاين، وبعدين «صورة الراس لوحدها». ارفع الصور من السوبر أدمن:
«متجر الروبوتات» ← «الإضافات والديزاينات» ← «ديزاين جديد». صورة الراس لازم تبقى PNG بخلفية شفافة، ولو Gemini طلّعها بخلفية اطلب منه «remove the background».

**القيود:** نفس الجوه في كل الديزاينات (ميني PC، كاميرا، مايكين، سماعة، موتور راس واحد). الراس بس اللي بتتحرك، يمين وشمال. مفيش إيدين ولا رجلين ولا عجل. وكل حاجة تتصنّع في مصر: طباعة 3D أو فايبر أو صاج.

---

## البرومت الأساسي (English — بيدّي نتايج أدق)

```
You are an industrial designer creating a REAL, MANUFACTURABLE shop robot called "Mouss" for Mouss Tec, an Egyptian company.
Mouss stands on a shop counter, greets customers, answers prices from the shop's stock and talks with them in Egyptian Arabic.

Hard constraints (do not break any):
- ONLY the head moves: it pans left/right on a short neck (about ±60°). No arms, no hands, no legs, no wheels, no tracks.
- Counter-top size: about 50–60 cm tall in total; base footprint about 30 × 25 cm.
- Same internals in every design: a mini PC (about 20 × 20 × 6 cm) inside the body/base; one camera behind a small window in the face;
  two microphone holes on the head; a speaker grille on the front of the body; a thin status light; a rear service door with a power inlet
  and ventilation slots.
- Eyes: two rounded-rectangle LED eyes behind a smoked acrylic visor (they glow in the design's accent colour).
- Manufacturable in Egypt with simple methods: 3D-printed PETG/ABS panels or a fiberglass shell, painted; optional sheet-metal base.
  No exotic materials, no transparent full-body domes, no floating parts, no impossible thin features.
- Brand: deep navy #1E2A57 as the main colour unless told otherwise, accent colour as given; a small "Mouss" wordmark on the chest only.
  No other text, no fake logos, no watermarks.
- Friendly, trustworthy, modern — a product a shop owner would put next to the cashier.

Deliver for this design, all at the same scale and proportions:
1) Front view, orthographic, plain light-grey background.
2) Side view, orthographic, plain light-grey background.
3) Back view, orthographic, showing the service door, power inlet and vents.
4) A 3/4 hero product render, studio lighting, plain light-grey background.
5) The same robot on the counter of a modern Egyptian car-parts shop, natural light, photorealistic.
Then, in a separate image: 6) THE HEAD ALONE, front view, centred, on a plain white background (no neck, no body) — I will remove the background.
```

## الاتجاهات الأربعة (اختار واحد مع كل رسالة)

**1. موس الكلاسيك — الودود**
```
Design direction: "Mouss Classic". Soft capsule-shaped head with large rounded corners, rounded rectangular body, glossy navy #1E2A57
with warm yellow #FFB800 eyes and accents. Approachable, playful but professional. Accent colour: #FFB800.
```

**2. موس الورشة — الصناعي**
```
Design direction: "Mouss Workshop". Rugged industrial look for car-parts shops and garages: matte graphite grey body, safety-yellow
#FFB800 accents, visible hex bolts, rubber bumper edges on the base, slightly angular head like a tool case. Tough but friendly.
Main colour: matte graphite #2B2F36. Accent colour: #FFB800.
```

**3. موس بريميوم — الأنيق**
```
Design direction: "Mouss Premium". Minimal and slim for showrooms and pharmacies: gloss white body with a navy #1E2A57 face visor,
thin light-blue #3B82F6 status line, precise seams, very clean surfaces. Elegant, calm, high-end. Main colour: gloss white #F5F7FA.
Accent colour: #3B82F6.
```

**4. موس كومباكت — الاقتصادي**
```
Design direction: "Mouss Compact". The cheapest to manufacture: fewer, simpler flat-ish panels, a smaller head on a short body (total
about 40 cm), the same parts inside. Navy #1E2A57 with mint #10B981 eyes. Honest and simple, still cute. Accent colour: #10B981.
```

## بعد ما تختار

- لو حتة في الديزاين صعب تتصنّع، قول لـ Gemini يعدّلها، مثلاً: `make the neck thicker and printable in two parts`.
- لكل ديزاين حط **زيادة السعر** في السوبر أدمن على حسب تمن الخامة والتشطيب. الكلاسيك ممكن يبقى «من غير زيادة»، والكومباكت ممكن يبقى أرخص لو سعره الأساسي أقل.
