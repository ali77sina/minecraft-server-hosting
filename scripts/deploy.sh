#!/bin/bash
# Deploy to Kubernetes cluster
# Assumes kubectl is configured and pointing to your cluster

set -e

echo "=== Deploying Minecraft Server Hosting ==="

# Apply Kubernetes manifests
echo "Creating namespace and RBAC..."
kubectl apply -f k8s/namespace-rbac.yaml

echo "Deploying API service..."
kubectl apply -f k8s/api-deployment.yaml
kubectl apply -f k8s/api-service.yaml

# Wait for deployment
echo "Waiting for API deployment..."
kubectl rollout status deployment/mc-api -n minecraft --timeout=120s

# Get external IP
echo ""
echo "=== Deployment Complete ==="
echo ""
echo "Getting API service external IP..."

EXTERNAL_IP=""
for i in {1..12}; do
    EXTERNAL_IP=$(kubectl get svc mc-api-service -n minecraft -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null)
    if [ -n "$EXTERNAL_IP" ]; then
        break
    fi
    echo "Waiting for external IP... ($i/12)"
    sleep 10
done

if [ -n "$EXTERNAL_IP" ]; then
    echo ""
    echo "API URL: http://$EXTERNAL_IP:8080"
    echo "Health check: curl http://$EXTERNAL_IP:8080/health"
else
    echo ""
    echo "External IP not yet assigned. Check with:"
    echo "  kubectl get svc mc-api-service -n minecraft"
fi
