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

| Méthode | Endpoint                  | Description                                   |
|---------|---------------------------|-----------------------------------------------|
| GET     | `/health`                 | État du service                               |
| GET     | `/api/orders?userId=...`  | Liste des commandes d'un utilisateur          |
| GET     | `/api/orders/{id}`        | Détail d'une commande                         |
| POST    | `/api/orders`             | Création d'une commande                       |
| PATCH   | `/api/orders/{id}/status` | Changement de statut (transitions contrôlées) |
| POST    | `/api/orders/{id}/cancel` | Annulation d'une commande                     |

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

## Règles métier

- Les **prix et noms** des produits viennent toujours de Catalog, jamais du client.
- Les lignes portant sur le même produit sont **regroupées** avant la réservation du stock.
- Le stock est **réservé** à la création de la commande et **libéré** en cas d'échec ou d'annulation.
- Une commande est créée avec le statut `PENDING_PAYMENT`. Une transition de statut interdite renvoie `409`.
- L'**annulation** n'est possible que pour une commande `PENDING_PAYMENT` ou `PAID`, et elle est refusée si l'expédition est déjà partie.

## Format des erreurs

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


## Déploiement Kubernetes (LAB 7)

Les manifestes sont dans le dossier `k8s/`.

| Fichier | Rôle |
|---------|------|
| `deployment.yaml` | Deployment `orders-deployment` : 3 réplicas, sondes `/health`, requests/limits CPU et mémoire |
| `service.yaml` | Service `ClusterIP` `orders-service` (port 8084), accessible uniquement dans le cluster |
| `nginx.conf` | Configuration NGINX : répartition pondérée (weights 5, 3 et 2) entre les 3 réplicas |
| `nginx-deployment.yaml` | Deployment NGINX (image officielle, `nginx.conf` monté depuis un ConfigMap) |
| `nginx-service.yaml` | Service `ClusterIP` donnant accès à NGINX |

### Déployer

```bash
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml
kubectl create configmap nginx-config --from-file=nginx.conf=k8s/nginx.conf
kubectl apply -f k8s/nginx-deployment.yaml
kubectl apply -f k8s/nginx-service.yaml
kubectl get pods -o wide
```

### Tester

```bash
kubectl port-forward service/nginx-orders-service 18080:80
curl -i http://localhost:18080/health
```

L'en-tête `X-Upstream` indique le Pod qui a répondu.

### Tolérance aux pannes

Si un Pod est supprimé, Kubernetes en recrée un automatiquement pour revenir à 3 réplicas. Le nouveau Pod a une nouvelle IP : il faut la reporter dans `nginx.conf`, recréer le ConfigMap, puis lancer `kubectl rollout restart deployment nginx-orders`.
