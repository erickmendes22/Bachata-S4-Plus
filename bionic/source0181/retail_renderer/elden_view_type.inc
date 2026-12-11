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

