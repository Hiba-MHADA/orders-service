# Orders Service

Microservice de gestion des commandes de la plateforme e-commerce (projet Microservice-oriented Architectures, Master DSBD, FSBM, Université Hassan II de Casablanca).

Il est développé avec **FastAPI** (Python), stocke les commandes dans **SQLite** et communique avec les autres services du projet :

| Service   | Protocole | Rôle                                                       |
|-----------|-----------|------------------------------------------------------------|
| Catalog   | HTTP/REST | Prix et noms des produits (jamais fournis par le frontend) |
| Inventory | gRPC      | Réservation et libération du stock                         |
| Shipping  | HTTP/REST | Consultation et annulation des expéditions                 |

## Structure du projet

```
orders-service/
├── main.py                  # API FastAPI (endpoints, règles métier)
├── inventory_client.py      # Client gRPC vers le service Inventory
├── inventory_pb2.py         # Code généré depuis le fichier proto
├── inventory_pb2_grpc.py    # Code généré depuis le fichier proto
├── proto/inventory.proto    # Contrat gRPC d'Inventory
├── requirements.txt
├── Dockerfile
└── .dockerignore
```

## Configuration

Variables d'environnement :

| Variable       | Valeur par défaut       | Description              |
|----------------|-------------------------|--------------------------|
| `CATALOG_URL`  | `http://localhost:8082` | URL du service Catalog   |
| `SHIPPING_URL` | `http://localhost:8086` | URL du service Shipping  |
| `DB_PATH`      | `orders.db`             | Chemin de la base SQLite |

## Lancer en local

```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8084
```

Documentation interactive (Swagger) : http://localhost:8084/docs

## Lancer avec Docker

```bash
docker build -t orders-service:1.0 .
docker run -p 8084:8084 orders-service:1.0
```

Image publiée sur Docker Hub : `hibamhada/orders-service:1.0`

## API

| Méthode | Endpoint                  | Description                                    |
|---------|---------------------------|------------------------------------------------|
| GET     | `/health`                 | État du service                                |
| GET     | `/api/orders?userId=...`  | Liste des commandes d'un utilisateur           |
| GET     | `/api/orders/{id}`        | Détail d'une commande                          |
| POST    | `/api/orders`             | Création d'une commande                        |
| PATCH   | `/api/orders/{id}/status` | Changement de statut (transitions contrôlées)  |
| POST    | `/api/orders/{id}/cancel` | Annulation d'une commande                      |

### Exemple : créer une commande

```json
POST /api/orders
{
  "userId": "user-1",
  "customer": {
    "name": "Hiba Mhada",
    "address": "12 Rue Exemple",
    "city": "Casablanca"
  },
  "items": [
    { "productId": 1, "quantity": 2 }
  ]
}
```

Réponse `201 Created` :

```json
{
  "id": "...",
  "userId": "user-1",
  "customer": { "name": "Hiba Mhada", "address": "12 Rue Exemple", "city": "Casablanca" },
  "shippingAddress": "12 Rue Exemple, Casablanca",
  "items": [ { "productId": 1, "name": "...", "quantity": 2, "price": 0.0 } ],
  "total": 0.0,
  "status": "PENDING_PAYMENT",
  "createdAt": "..."
}
```

## Règles métier

- Les **prix et noms** des produits viennent toujours de Catalog, jamais du client. Les formats de prix v1 (nombre) et v2 (`{"amount": ..., "currency": ...}`) sont acceptés.
- Les lignes portant sur le même produit sont **regroupées** avant la réservation du stock.
- Le stock est **réservé** à la création de la commande et **libéré** en cas d'échec d'enregistrement ou d'annulation.
- Une commande est créée avec le statut `PENDING_PAYMENT`. Les changements de statut suivent une table de transitions ; une transition interdite renvoie `409`.
- L'**annulation** n'est possible que pour une commande `PENDING_PAYMENT` ou `PAID`. Elle est refusée si l'expédition est déjà partie, et le changement de statut est atomique pour éviter une double libération du stock.
- Passer au statut `CANCELLED` par `PATCH` applique la même logique que `POST .../cancel`.

## Format des erreurs

Toutes les erreurs ont le même format :

```json
{ "error": "not_found", "message": "Order not found" }
```

| Code | `error`               |
|------|-----------------------|
| 400  | `bad_request`         |
| 404  | `not_found`           |
| 409  | `conflict`            |
| 500  | `internal_error`      |
| 502  | `bad_gateway`         |
| 503  | `service_unavailable` |

## Auteure

Hiba Mhada, Master Big Data & Data Science, FSBM, Université Hassan II de Casablanca.
