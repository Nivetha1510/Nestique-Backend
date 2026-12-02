"""The models that make up the store's CONTENT (what you edit in the admin panel), used by export_content,
import_content_replace and content_counts. Users, orders, carts, payments, chats, messages and sessions are NOT here."""

# Order matters for deleting: children first, parents last (Product is PROTECTed by nothing, but Category is by Product).
CONTENT_MODELS = [
    "promotions.Offer",
    "promotions.Coupon",
    "cms.Testimonial",
    "cms.Section",
    "cms.Page",
    "cms.NavItem",
    "cms.FooterLink",
    "cms.MediaAsset",
    "cms.SiteSettings",
    "blog.Post",
    "agent.KnowledgeArticle",
    "catalog.ProductImage",
    "catalog.Product",
    "catalog.Category",
]
