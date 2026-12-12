from rest_framework import serializers

from .models import Profile, Role, Store


class StoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = Store
        fields = ["id", "name", "hub", "city", "is_active"]
        read_only_fields = ["id"]


class ProfileSerializer(serializers.ModelSerializer):
    store = StoreSerializer(read_only=True)

    class Meta:
        model = Profile
        fields = ["role", "language", "phone", "store"]


class UserSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.EmailField()
    profile = ProfileSerializer()


class DemoLoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField()
    role = serializers.ChoiceField(choices=Role.choices, required=False)
