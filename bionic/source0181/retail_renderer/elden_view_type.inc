// The Port lowers cube descriptors before lookup. Keep the original AMD
// descriptor for SPIR-V face coordinates, but use one Vulkan view identity.
constexpr AmdGpu::ImageType EldenViewType(AmdGpu::ImageType type) {
    using enum AmdGpu::ImageType;
    return type == Cube ? Color2DArray : type;
}

constexpr bool EldenViewTypeCompatible(AmdGpu::ImageType view_type, AmdGpu::ImageType image_type) {
    using enum AmdGpu::ImageType;
    switch (view_type) {
    case Color1D:
    case Color1DArray:
        return image_type == Color1D || image_type == Color1DArray;
    case Color2D:
    case Color2DArray:
    case Color2DMsaa:
    case Color2DMsaaArray:
        return image_type == Color2D || image_type == Color2DArray ||
               image_type == Color2DMsaa || image_type == Color2DMsaaArray || image_type == Color3D;
    case Color3D:
        return image_type == Color3D;
    default:
        return false;
    }
}

